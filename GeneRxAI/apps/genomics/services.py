"""Parsing service for uploaded genetic profiles.

Turns a researcher-supplied CSV / TSV / VCF file into
:class:`~apps.genomics.models.GeneticProfileVariant` rows and links each call
to the curated ``diseases.GeneticVariant`` catalogue when a match exists.

Nothing is ever invented: lines that do not match the catalogue are stored
verbatim with ``is_recognised=False`` and counted as unrecognised (they are
never dropped or guessed at).
"""
from __future__ import annotations

import csv
import gzip
import io
import logging

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from apps.diseases.models import GeneticVariant

from .models import GeneticProfile, GeneticProfileVariant, GenomicImportLog

logger = logging.getLogger("generx.genomics")

# ---------------------------------------------------------------------------
# Header aliases (matched case-insensitively after normalisation)
# ---------------------------------------------------------------------------
GENE_KEYS = {"gene", "gene_symbol", "genesymbol", "gene_name", "genename", "symbol", "gene_id"}
RSID_KEYS = {"rsid", "rs_id", "rs", "dbsnp", "dbsnp_id", "snp", "snp_id", "variant_id"}
ALLELE_KEYS = {
    "allele",
    "allele_name",
    "allel",
    "star",
    "star_allele",
    "star-allele",
    "diplotype",
    "haplotype",
    "variant",
    "variant_name",
}
GENOTYPE_KEYS = {"genotype", "genotype_call", "gt", "call", "result", "genotype_string"}
QUALITY_KEYS = {"quality", "qual", "q", "confidence", "score"}
CHROM_KEYS = {"chromosome", "chrom", "chr"}
POSITION_KEYS = {"position", "pos", "coordinate", "coordinates", "bp", "start", "location"}


# ---------------------------------------------------------------------------
# Small conversion helpers
# ---------------------------------------------------------------------------
def _to_int(value) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _quality_from_value(value) -> str:
    """Map a free-form quality string to a :class:`CallQuality` value."""
    text = (value or "").strip().lower()
    if text in {"." , "na", "n/a", "nan", "missing", "none"}:
        return GeneticProfileVariant.CallQuality.MISSING
    try:
        number = float(text)
    except ValueError:
        return GeneticProfileVariant.CallQuality.HIGH
    if number >= 30:
        return GeneticProfileVariant.CallQuality.HIGH
    if number >= 10:
        return GeneticProfileVariant.CallQuality.MODERATE
    return GeneticProfileVariant.CallQuality.LOW


def _genotype_quality(genotype: str, quality_value) -> str:
    genotype = (genotype or "").strip()
    if genotype.replace("|", "/") in {"", ".", "./."}:
        return GeneticProfileVariant.CallQuality.MISSING
    return _quality_from_value(quality_value)


def _cell(row: list[str], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


# ---------------------------------------------------------------------------
# Format detection + header mapping
# ---------------------------------------------------------------------------
def _detect_format(text: str, source_type: str) -> str | None:
    """Return ``'vcf'``, ``'tsv'``, ``'csv'`` or ``None`` when undetectable."""
    stripped = text.lstrip()
    if stripped.startswith("##fileformat=VCF") or any(
        line.startswith("#CHROM") for line in text.splitlines()[:200]
    ):
        return "vcf"

    for line in text.splitlines():
        sample = line.strip()
        if not sample or sample.startswith("#"):
            continue
        tabs = sample.count("\t")
        commas = sample.count(",")
        if tabs and tabs >= commas:
            return "tsv"
        if commas:
            return "csv"
        return source_type if source_type in ("csv", "tsv") else "tsv"
    return None


def _column_index(header: list[str]) -> dict[str, int] | None:
    normalized = [name.strip().lower().replace(" ", "_") for name in header]
    index: dict[str, int] = {}
    groups = (
        ("gene", GENE_KEYS),
        ("rsid", RSID_KEYS),
        ("allele", ALLELE_KEYS),
        ("genotype", GENOTYPE_KEYS),
        ("quality", QUALITY_KEYS),
        ("chromosome", CHROM_KEYS),
        ("position", POSITION_KEYS),
    )
    for key, aliases in groups:
        for position, name in enumerate(normalized):
            if name in aliases:
                index[key] = position
                break
    if not any(key in index for key in ("gene", "rsid", "allele")):
        return None
    return index


# ---------------------------------------------------------------------------
# Catalogue matching
# ---------------------------------------------------------------------------
def _catalogue_maps() -> tuple[dict, dict, dict]:
    """Build lookup maps from the curated variant catalogue in one query."""
    by_rsid: dict[str, GeneticVariant] = {}
    by_name: dict[str, GeneticVariant] = {}
    by_gene_name: dict[tuple[str, str], GeneticVariant] = {}
    for variant in GeneticVariant.objects.select_related("gene").iterator():
        rsid = (variant.rsid or "").strip().lower()
        if rsid:
            by_rsid.setdefault(rsid, variant)
        name = (variant.name or "").strip().lower()
        if name:
            by_name.setdefault(name, variant)
            gene_symbol = (variant.gene.symbol or "").strip().lower()
            if gene_symbol:
                by_gene_name.setdefault((gene_symbol, name), variant)
    return by_rsid, by_name, by_gene_name


def _match_variant(
    rsid: str, allele: str, gene_symbol: str, maps: tuple[dict, dict, dict]
) -> GeneticVariant | None:
    by_rsid, by_name, by_gene_name = maps
    if rsid:
        match = by_rsid.get(rsid.strip().lower())
        if match:
            return match
    if allele:
        key = allele.strip().lower()
        match = by_name.get(key)
        if match:
            return match
        if gene_symbol:
            match = by_gene_name.get((gene_symbol.strip().lower(), key))
            if match:
                return match
    return None


# ---------------------------------------------------------------------------
# Per-format parsers -> list of raw record dicts
# ---------------------------------------------------------------------------
def _parse_delimited(text: str, fmt: str) -> tuple[list[dict], int, int, bool]:
    delimiter = "\t" if fmt == "tsv" else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)

    header: list[str] | None = None
    for row in reader:
        if row and any(cell.strip() for cell in row):
            header = [cell.strip() for cell in row]
            break
    if header is None:
        return [], 0, 0, False

    index = _column_index(header)
    if index is None:
        return [], 0, 0, False

    records: list[dict] = []
    lines_read = 0
    skipped = 0
    for row in reader:
        if not row or not any(cell.strip() for cell in row):
            continue
        lines_read += 1
        record = {
            "gene": _cell(row, index.get("gene")),
            "rsid": _cell(row, index.get("rsid")),
            "allele": _cell(row, index.get("allele")),
            "genotype": _cell(row, index.get("genotype")),
            "chromosome": _cell(row, index.get("chromosome")),
            "position": _to_int(_cell(row, index.get("position"))),
            "quality": _quality_from_value(_cell(row, index.get("quality"))),
            "raw_line": delimiter.join(row),
        }
        if not (record["gene"] or record["rsid"] or record["allele"] or record["genotype"]):
            skipped += 1
            continue
        records.append(record)
    return records, lines_read, skipped, True


def _parse_vcf(text: str) -> tuple[list[dict], int, int]:
    records: list[dict] = []
    lines_read = 0
    skipped = 0
    header: list[str] | None = None

    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        if not line:
            continue
        if line.startswith("##"):
            continue
        if line.startswith("#"):
            header = [column.strip().upper().lstrip("#") for column in line.split("\t")]
            continue
        if header is None:
            skipped += 1
            continue

        lines_read += 1
        fields = line.split("\t")
        if len(fields) < 8:
            skipped += 1
            continue
        values = dict(zip(header, fields))

        identifier = (values.get("ID", "") or "").split(";")[0].strip()
        rsid = identifier if identifier and identifier != "." else ""

        genotype = ""
        try:
            format_index = header.index("FORMAT")
            if len(fields) > format_index + 1:
                keys = (values.get("FORMAT", "") or "").split(":")
                calls = fields[format_index + 1].split(":")
                if "GT" in keys:
                    gt_index = keys.index("GT")
                    genotype = calls[gt_index] if gt_index < len(calls) else ""
                elif calls:
                    genotype = calls[0]
        except ValueError:
            pass

        records.append(
            {
                "gene": "",
                "rsid": rsid,
                "allele": "",
                "genotype": genotype,
                "chromosome": (values.get("CHROM", "") or "").strip(),
                "position": _to_int(values.get("POS", "")),
                "quality": _genotype_quality(genotype, values.get("QUAL", "")),
                "raw_line": line,
            }
        )
    return records, lines_read, skipped


def _build_variant(
    profile: GeneticProfile, record: dict, maps: tuple[dict, dict, dict]
) -> GeneticProfileVariant:
    gene = record.get("gene", "")
    rsid = record.get("rsid", "")
    allele = record.get("allele", "")

    matched = _match_variant(rsid, allele, gene, maps)
    if matched is not None:
        gene = gene or matched.gene.symbol
        rsid = rsid or matched.rsid

    return GeneticProfileVariant(
        profile=profile,
        variant=matched,
        gene_symbol=(gene or "")[:40],
        rsid=(rsid or "")[:24],
        allele_name=(allele or "")[:120],
        chromosome=(record.get("chromosome") or "")[:8],
        position=record.get("position"),
        genotype=(record.get("genotype") or "")[:64],
        quality=record.get("quality") or GeneticProfileVariant.CallQuality.HIGH,
        raw_line=record.get("raw_line", ""),
        is_recognised=matched is not None,
    )


_LOG_STATUS = {
    GeneticProfile.Status.READY: "succeeded",
    GeneticProfile.Status.PARTIAL: "partial",
    GeneticProfile.Status.FAILED: "failed",
    GeneticProfile.Status.UNSUPPORTED: "unsupported",
}


def parse_profile(profile: GeneticProfile) -> dict:
    """Parse ``profile.upload`` into variant rows and update ``profile``.

    Returns a JSON-friendly summary dict describing what happened.
    """
    log = GenomicImportLog.objects.create(profile=profile, status="running")
    profile.status = GeneticProfile.Status.PARSING
    profile.save(update_fields=["status", "updated_at"])

    # Re-parsing is idempotent: previous calls are cleared first.
    profile.variant_calls.all().delete()

    def finish(
        status: str,
        fmt: str | None,
        message: str,
        *,
        stored: int = 0,
        lines_read: int = 0,
        skipped: int = 0,
        recognised: int = 0,
        unknown: int = 0,
    ) -> dict:
        profile.status = status
        profile.total_variants = stored
        profile.recognised_variants = recognised
        profile.unknown_variants = unknown
        profile.parse_log = message
        profile.save(
            update_fields=[
                "status",
                "total_variants",
                "recognised_variants",
                "unknown_variants",
                "parse_log",
                "updated_at",
            ]
        )
        log.finished_at = timezone.now()
        log.lines_read = lines_read
        log.lines_imported = stored
        log.lines_skipped = skipped
        log.status = _LOG_STATUS.get(status, status)
        log.message = message
        log.save()
        logger.info(
            "Parsed genomic profile %s (%s): status=%s stored=%s recognised=%s unknown=%s skipped=%s",
            profile.pk,
            fmt,
            status,
            stored,
            recognised,
            unknown,
            skipped,
        )
        return {
            "format": fmt,
            "status": status,
            "message": message,
            "lines_read": lines_read,
            "lines_imported": stored,
            "lines_skipped": skipped,
            "recognised": recognised,
            "unknown": unknown,
        }

    upload = profile.upload
    if not upload:
        return finish(
            GeneticProfile.Status.FAILED, None, "No file was attached to this profile."
        )

    try:
        with upload.open("rb") as handle:
            raw = handle.read()
    except OSError as exc:  # pragma: no cover - defensive
        return finish(
            GeneticProfile.Status.FAILED, None, f"Could not read the uploaded file: {exc}"
        )

    max_mb = int(getattr(settings, "MAX_UPLOAD_SIZE_MB", 20))
    if len(raw) > max_mb * 1024 * 1024:
        return finish(
            GeneticProfile.Status.FAILED,
            None,
            f"File is larger than the configured {max_mb} MB upload limit.",
        )

    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except OSError as exc:
            return finish(
                GeneticProfile.Status.FAILED, None, f"Could not decompress gzip file: {exc}"
            )

    text = raw.decode("utf-8", errors="replace")
    if "\ufffd" in text[:4096]:
        text = raw.decode("latin-1", errors="replace")

    fmt = _detect_format(text, profile.source_type)
    if fmt is None:
        return finish(
            GeneticProfile.Status.UNSUPPORTED,
            None,
            "Could not detect a supported CSV, TSV or VCF structure in the file.",
        )

    try:
        if fmt == "vcf":
            parsed, lines_read, skipped = _parse_vcf(text)
        else:
            parsed, lines_read, skipped, header_ok = _parse_delimited(text, fmt)
            if not header_ok:
                return finish(
                    GeneticProfile.Status.UNSUPPORTED,
                    fmt,
                    "No gene / rsid / allele columns were found in the file header.",
                    lines_read=lines_read,
                    skipped=skipped,
                )
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("Failed to parse genomic profile %s", profile.pk)
        return finish(GeneticProfile.Status.FAILED, fmt, f"Parsing failed: {exc}")

    maps = _catalogue_maps()
    objects: list[GeneticProfileVariant] = []
    recognised = 0
    unknown = 0
    for record in parsed:
        variant = _build_variant(profile, record, maps)
        if variant.is_recognised:
            recognised += 1
        else:
            unknown += 1
        objects.append(variant)

    with transaction.atomic():
        GeneticProfileVariant.objects.bulk_create(objects, batch_size=500)

    stored = len(objects)
    if stored == 0:
        if lines_read == 0:
            return finish(
                GeneticProfile.Status.UNSUPPORTED,
                fmt,
                f"The {fmt.upper()} file contained no data rows to import.",
            )
        return finish(
            GeneticProfile.Status.PARTIAL,
            fmt,
            f"The {fmt.upper()} file was read ({lines_read} data lines) but no usable "
            "variant rows could be stored.",
            lines_read=lines_read,
            skipped=skipped,
        )

    if unknown == 0 and skipped == 0:
        return finish(
            GeneticProfile.Status.READY,
            fmt,
            f"{stored} variant call(s) parsed from {fmt.upper()}; all matched the catalogue.",
            stored=stored,
            lines_read=lines_read,
            skipped=skipped,
            recognised=recognised,
            unknown=unknown,
        )

    parts = [f"{stored} variant call(s) parsed from {fmt.upper()}: {recognised} matched"]
    parts.append(f"{unknown} unrecognised")
    if skipped:
        parts.append(f"{skipped} line(s) skipped")
    return finish(
        GeneticProfile.Status.PARTIAL,
        fmt,
        ", ".join(parts) + ".",
        stored=stored,
        lines_read=lines_read,
        skipped=skipped,
        recognised=recognised,
        unknown=unknown,
    )


def coverage_summary(profile: GeneticProfile) -> dict:
    """Per-gene recognised vs unknown variant counts for a profile."""
    rows = (
        profile.variant_calls.values("gene_symbol")
        .annotate(
            total=Count("id"),
            recognised=Count("id", filter=Q(is_recognised=True)),
            unknown=Count("id", filter=Q(is_recognised=False)),
        )
        .order_by("-total", "gene_symbol")
    )
    genes = [
        {
            "symbol": row["gene_symbol"] or "Unmapped",
            "total": row["total"],
            "recognised": row["recognised"],
            "unknown": row["unknown"],
        }
        for row in rows
    ]
    return {
        "total": profile.total_variants,
        "recognised": profile.recognised_variants,
        "unknown": profile.unknown_variants,
        "genes": genes,
    }


# ---------------------------------------------------------------------------
# Genome ideogram
# ---------------------------------------------------------------------------
# Reference GRCh38 chromosome lengths in base pairs.  These are public genome
# assembly constants (not research claims) and are used only to lay out the
# ideogram proportionally.
CHROMOSOME_LENGTHS: tuple[tuple[str, int], ...] = (
    ("1", 248956422), ("2", 242193529), ("3", 198295559), ("4", 190214555),
    ("5", 181538259), ("6", 170805979), ("7", 159345973), ("8", 145138636),
    ("9", 138394717), ("10", 133797422), ("11", 135086622), ("12", 133275309),
    ("13", 114364328), ("14", 107043718), ("15", 101991189), ("16", 90338345),
    ("17", 83257441), ("18", 80373285), ("19", 58617616), ("20", 64444167),
    ("21", 46709983), ("22", 50818468), ("X", 156040895), ("Y", 57227415),
)

_MAP_W, _MAP_H = 1000, 300
_MAP_TOP, _MAP_BOTTOM = 20, 26
_MAP_MARKER_CAP = 600


def _norm_chrom(value: str | None) -> str:
    text = (value or "").strip().lower()
    if text.startswith("chr"):
        text = text[3:]
    return text.upper()


def chromosome_map_data(variant_calls) -> dict:
    """Build SVG geometry for a genome ideogram from real variant positions.

    Returns ``has_data=False`` (and no chromosomes) when no call carries a
    usable chromosome + position, so the template can skip the whole block
    instead of drawing an empty frame.
    """
    buckets: dict[str, list] = {}
    unplaced = 0
    for call in variant_calls:
        chrom = _norm_chrom(getattr(call, "chromosome", ""))
        position = getattr(call, "position", None)
        if chrom and position is not None and position >= 0:
            buckets.setdefault(chrom, []).append(call)
        else:
            unplaced += 1

    if not buckets:
        return {"has_data": False, "chromosomes": [], "plotted": 0, "unplaced": unplaced}

    known = {name for name, _ in CHROMOSOME_LENGTHS}
    for chrom, calls in buckets.items():
        if chrom not in known:
            unplaced += len(calls)

    max_len = max(length for _, length in CHROMOSOME_LENGTHS)
    usable = _MAP_H - _MAP_TOP - _MAP_BOTTOM
    step = _MAP_W / len(CHROMOSOME_LENGTHS)
    bar_w = max(step * 0.42, 6.0)

    chromosomes = []
    plotted = 0
    truncated = False
    for index, (name, length) in enumerate(CHROMOSOME_LENGTHS):
        bar_h = max(usable * (length / max_len), 4.0)
        x = index * step + (step - bar_w) / 2.0
        y = _MAP_TOP + (usable - bar_h) / 2.0

        markers = []
        for call in buckets.get(name, []):
            if not (0 <= call.position <= length):
                unplaced += 1
                continue
            if plotted >= _MAP_MARKER_CAP:
                truncated = True
                break
            markers.append(
                {
                    "cx": round(x + bar_w / 2.0, 2),
                    "cy": round(y + bar_h * (call.position / length), 2),
                    "recognised": bool(getattr(call, "is_recognised", False)),
                    "title": (
                        f"{call.gene_symbol or 'Unmapped'}"
                        f" {call.rsid or call.allele_name or ''}".strip()
                        + f" · chr{name}:{call.position}"
                    ),
                }
            )
            plotted += 1

        chromosomes.append(
            {
                "name": name,
                "x": round(x, 2),
                "y": round(y, 2),
                "w": round(bar_w, 2),
                "h": round(bar_h, 2),
                "cx": round(x + bar_w / 2.0, 2),
                "label_y": _MAP_TOP + usable + 18,
                "markers": markers,
            }
        )

    return {
        "has_data": plotted > 0,
        "chromosomes": chromosomes,
        "plotted": plotted,
        "unplaced": unplaced,
        "truncated": truncated,
        "view_width": _MAP_W,
        "view_height": _MAP_H,
        "marker_cap": _MAP_MARKER_CAP,
    }
