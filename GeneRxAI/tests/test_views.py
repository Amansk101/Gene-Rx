"""Smoke tests for the public site and access control."""
from __future__ import annotations

from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User, UserRole
from apps.genomics.models import GeneticProfile, GeneticProfileVariant
from apps.genomics.services import chromosome_map_data


class PublicSiteTests(TestCase):
    def test_landing_page_renders(self):
        response = self.client.get(reverse("core:landing"))
        self.assertEqual(response.status_code, 200)

    def test_landing_page_has_interactive_and_assistant_sections(self):
        response = self.client.get(reverse("core:landing"))
        body = response.content.decode()
        for anchor in ("molecular-lab", "assistant", "start", "capabilities"):
            with self.subTest(anchor=anchor):
                self.assertIn(f'id="{anchor}"', body)
        self.assertIn('data-generx-viewer="molecule"', body)

    def test_landing_hero_renders_instrument_panels(self):
        response = self.client.get(reverse("core:landing"))
        body = response.content.decode()
        # The framed 3D hero stage and its layer strip are present.
        self.assertIn("data-helix-shell", body)
        self.assertIn('class="hero-depth"', body)
        # Left/right scientific panels render from real context.
        self.assertIn("Catalogue composition", body)
        self.assertIn("Model integrity", body)

    def test_public_nav_fits_a_single_row(self):
        response = self.client.get(reverse("core:landing"))
        body = response.content.decode()
        # Optional links collapse into the always-present "More" menu and the
        # deep links never render inline on the desktop bar.
        self.assertIn("public-nav__more", body)
        self.assertIn("public-nav__deep", body)
        self.assertEqual(body.count("public-nav__more-opt"), 2)

    def test_health_probe_returns_ok(self):
        response = self.client.get(reverse("core:healthz"))
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["database"], "up")


class AccessControlTests(TestCase):
    def test_dashboard_requires_login(self):
        response = self.client.get("/dashboard/")
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response["Location"])

    def test_api_requires_authentication(self):
        response = self.client.get("/api/v1/ai/models/")
        self.assertIn(response.status_code, {401, 403})


class ExplainabilityViewTests(TestCase):
    def test_explainability_requires_login(self):
        response = self.client.get(reverse("ai_engine:explainability"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response["Location"])

    def test_explainability_renders_for_authorized_user(self):
        user = User.objects.create_user(
            username="explainer",
            email="explainer@example.com",
            password="s3cret-pass",
            role=UserRole.BIOMEDICAL_RESEARCHER,
        )
        self.assertTrue(user.has_capability("view_model_registry"))
        self.client.force_login(user)
        response = self.client.get(reverse("ai_engine:explainability"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Explainable AI")


class ExplainabilityNetworkTests(TestCase):
    """An active model version with real importances drives the 3D network."""

    def test_network_viewer_renders_from_real_importances(self):
        from apps.ai_engine.models import MLModel, MLModelVersion

        user = User.objects.create_user(
            username="network-user",
            email="network-user@example.com",
            password="s3cret-pass",
            role=UserRole.BIOMEDICAL_RESEARCHER,
        )
        self.client.force_login(user)

        model = MLModel.objects.create(
            name="Repurposing baseline",
            slug="repurposing-baseline",
            task_type=MLModel.TaskType.DRUG_REPURPOSING,
            is_available=True,
        )
        MLModelVersion.objects.create(
            model=model,
            version="1",
            algorithm="RandomForestClassifier",
            library="scikit-learn",
            artifact_path="/tmp/model.joblib",
            feature_names=["molecular_weight", "logp"],
            metrics={
                "test_roc_auc": 0.81,
                "top_features": [
                    {"feature": "molecular_weight", "importance_mean": 0.42, "importance_std": 0.03},
                    {"feature": "logp", "importance_mean": 0.18, "importance_std": 0.02},
                ],
            },
            is_active=True,
        )

        response = self.client.get(reverse("ai_engine:explainability"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('data-generx-viewer="network"', body)
        # The per-version JSON graph payload is injected under a stable id.
        self.assertIn('id="explain-network-0"', body)
        # Only the real measured feature names appear in the network payload.
        self.assertIn("molecular_weight", body)
        self.assertIn("logp", body)


class AuthPagesTests(TestCase):
    def test_login_page_renders_with_password_toggle(self):
        response = self.client.get(reverse("accounts:login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "password-field__toggle")

    def test_register_page_renders_with_password_toggles(self):
        response = self.client.get(reverse("accounts:register"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode().count("password-field__toggle"), 2)

    def test_register_creates_account(self):
        response = self.client.post(
            reverse("accounts:register"),
            {
                "first_name": "Ada",
                "last_name": "Lovelace",
                "username": "ada",
                "email": "ada@example.com",
                "role": UserRole.RESEARCHER,
                "password1": "an-example-passphrase-42",
                "password2": "an-example-passphrase-42",
                "acknowledge": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(username="ada").exists())


class MolecularAnalysisTests(TestCase):
    """The molecular module renders live PubChem data (provider mocked)."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="molecule-user",
            email="molecule-user@example.com",
            password="s3cret-pass",
            role=UserRole.BIOMEDICAL_RESEARCHER,
        )
        self.client.force_login(self.user)

    def test_empty_page_renders_a_form(self):
        response = self.client.get(reverse("drugs:molecular"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="q"')

    def test_lookup_renders_viewer_and_descriptors(self):
        from unittest import mock

        fake = {
            "cid": 2244,
            "title": "Aspirin",
            "iupac_name": "2-acetoxybenzoic acid",
            "inchi_key": "BSYNRYMUTXBXSQ-UHFFFAOYSA-N",
            "smiles": "CC(=O)Oc1ccccc1C(=O)O",
            "rows": [{"key": "MolecularWeight", "label": "Molecular weight", "value": 180.16, "unit": "g/mol"}],
            "structure_3d_url": "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/2244/SDF?record_type=3d",
            "record_url": "https://pubchem.ncbi.nlm.nih.gov/compound/2244",
        }
        with mock.patch("apps.drugs.views.resolve_cid", return_value=2244), \
             mock.patch("apps.drugs.views.fetch_descriptors", return_value=dict(fake)):
            response = self.client.get(reverse("drugs:molecular"), {"q": "2244"})

        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('data-generx-viewer="molecule"', body)
        self.assertIn("Aspirin", body)
        self.assertIn("Molecular weight", body)

    def test_provider_error_is_surfaced(self):
        from unittest import mock

        from apps.drugs.molecular import MolecularError

        with mock.patch("apps.drugs.views.resolve_cid", side_effect=MolecularError("pubchem", "boom")):
            response = self.client.get(reverse("drugs:molecular"), {"q": "nope"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "boom")


class RepurposingViewerTests(TestCase):
    """Candidate rows carry the real PubChem CID used by the 3D viewer."""

    def test_attach_pubchem_cids_fills_and_defaults(self):
        from apps.ai_engine.views import _attach_pubchem_cids
        from apps.drugs.models import Drug

        with_cid = Drug.objects.create(name="Aspirin", pubchem_cid="2244")
        without_cid = Drug.objects.create(name="Mystery compound", pubchem_cid="")

        candidates = [
            {"drug_id": with_cid.pk, "drug_name": "Aspirin"},
            {"drug_id": without_cid.pk, "drug_name": "Mystery compound"},
            {"drug_id": None, "drug_name": "Unlinked"},
        ]
        _attach_pubchem_cids(candidates)

        self.assertEqual(candidates[0]["pubchem_cid"], "2244")
        self.assertEqual(candidates[1]["pubchem_cid"], "")
        self.assertEqual(candidates[2]["pubchem_cid"], "")


class ModuleSweepTests(TestCase):
    """Every redesigned module page must render (not 500) for an admin."""

    MODULE_ROUTES = [
        "dashboard:home",
        "ai_engine:repurposing",
        "ai_engine:model_list",
        "ai_engine:job_list",
        "ai_engine:assistant",
        "ai_engine:explainability",
        "pharmacogenomics:analyzer",
        "pharmacogenomics:history",
        "interactions:checker",
        "adverse_reactions:analyzer",
        "research:project_list",
        "datasets:list",
        "reports:list",
        "reports:generate",
        "drugs:list",
        "drugs:molecular",
        "diseases:list",
        "genomics:profile_list",
        "accounts:settings",
        "accounts:profile",
        "administration:home",
        "core:search",
    ]

    def setUp(self):
        self.admin = User.objects.create_user(
            username="sweep-admin",
            email="sweep-admin@example.com",
            password="s3cret-pass",
            role=UserRole.ADMINISTRATOR,
        )
        self.client.force_login(self.admin)

    def test_every_module_renders(self):
        for name in self.MODULE_ROUTES:
            with self.subTest(route=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200, f"{name} returned {response.status_code}")


class GenomeMapTests(TestCase):
    """The genome ideogram is laid out from real variant coordinates only."""

    def test_map_places_known_chromosomes_and_counts_the_rest(self):
        from types import SimpleNamespace

        calls = [
            SimpleNamespace(gene_symbol="CYP2D6", rsid="rs3892097", allele_name="",
                            chromosome="6", position=42524244, is_recognised=True),
            SimpleNamespace(gene_symbol="TPMT", rsid="rs1800462", allele_name="",
                            chromosome="chr6", position=18143955, is_recognised=True),
            SimpleNamespace(gene_symbol="VKORC1", rsid="rs9923231", allele_name="",
                            chromosome="16", position=31096368, is_recognised=False),
            SimpleNamespace(gene_symbol="BADCHR", rsid="rs0", allele_name="",
                            chromosome="chrZ", position=123, is_recognised=False),
            SimpleNamespace(gene_symbol="NOPOS", rsid="rs1", allele_name="",
                            chromosome="1", position=None, is_recognised=False),
        ]
        data = chromosome_map_data(calls)
        self.assertTrue(data["has_data"])
        self.assertEqual(data["plotted"], 3)
        self.assertEqual(data["unplaced"], 2)
        self.assertEqual(len(data["chromosomes"]), 24)
        self.assertEqual(sum(len(c["markers"]) for c in data["chromosomes"]), 3)

    def test_map_is_empty_without_coordinates(self):
        from types import SimpleNamespace

        data = chromosome_map_data([
            SimpleNamespace(gene_symbol="X", rsid="rs1", allele_name="",
                            chromosome="", position=None, is_recognised=False),
        ])
        self.assertFalse(data["has_data"])
        self.assertEqual(data["chromosomes"], [])

    def test_profile_detail_renders_genome_map(self):
        user = User.objects.create_user(
            username="map-owner",
            email="map-owner@example.com",
            password="s3cret-pass",
            role=UserRole.BIOMEDICAL_RESEARCHER,
        )
        profile = GeneticProfile.objects.create(
            owner=user, name="Map profile", source_type="vcf", status="ready"
        )
        GeneticProfileVariant.objects.create(
            profile=profile, gene_symbol="CYP2D6", rsid="rs3892097",
            chromosome="6", position=42524244, is_recognised=True,
        )
        self.client.force_login(user)
        response = self.client.get(reverse("genomics:profile_detail", args=[profile.pk]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn('class="chromosome-map"', body)
        self.assertEqual(body.count('class="chr-marker"'), 1)
