"""The Railway template spec (deploy/railway/template.toml) stays in step with the app, the release
images and the pages that tell people what to paste (docs/railway-template.md, docs/installation.md)."""
import re
import tomllib
from pathlib import Path

import pytest

from app.config import Settings

ROOT = Path(__file__).resolve().parent.parent
SPEC = tomllib.loads((ROOT / "deploy" / "railway" / "template.toml").read_text())
VAUNDRO = SPEC["services"]["Vaundro"]
WORKER = SPEC["addons"]["Transcribe"]
FIELDS = {name.upper() for name in Settings.model_fields}
NOT_APP_SETTINGS = {"PORT", "FORWARDED_ALLOW_IPS"}  # read by Railway and by uvicorn, not by the app
# Values that belong to one server and must never ship in a template everyone deploys.
NEVER = {"AI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "AZURE_OPENAI_API_KEY", "RAILWAY_AUDIT_TOKEN",
         "SENTRY_DSN", "SMTP_PASSWORD", "RESEND_API_KEY", "POLAR_ACCESS_TOKEN", "POLAR_WEBHOOK_SECRET",
         "BACKUP_S3_SECRET_ACCESS_KEY", "HOSTED", "STAGING", "DEMO_MODE", "OPERATOR_EMAILS", "USAGE_VIEW_PASSWORD"}


def env_block(variables: dict) -> str:
    return "\n".join(f"{k}={v}" for k, v in variables.items())


def minor_version() -> str:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    return ".".join(version.split(".")[:2])


@pytest.mark.parametrize("variables", [VAUNDRO["variables"], WORKER["variables"]], ids=["app", "worker"])
def test_every_variable_is_a_setting(variables):
    unknown = set(variables) - FIELDS - NOT_APP_SETTINGS
    assert not unknown, f"not settings of the app: {sorted(unknown)}"
    assert not set(variables) & NEVER


def test_secrets_are_generated_for_each_deploy():
    v = VAUNDRO["variables"]
    assert v["SECRET_KEY"].startswith("${{secret(") and v["SETUP_TOKEN"].startswith("${{secret(")
    # Anything that looks like a secret is generated or referenced, never written out.
    for name, value in {**v, **WORKER["variables"]}.items():
        if re.search(r"KEY|TOKEN|SECRET|PASSWORD|DSN", name):
            assert value.startswith("${{"), name
    # 64 hex characters, as `openssl rand -hex 32` would make.
    assert re.fullmatch(r'\$\{\{secret\(64, "abcdef0123456789"\)\}\}', v["SECRET_KEY"])


def test_resolved_variables_give_a_working_configuration():
    """What Railway hands the app once references are filled in."""
    resolved = {
        "DATABASE_URL": "postgresql://postgres:pw@postgres.railway.internal:5432/railway",
        "SECRET_KEY": "ab" * 32, "SETUP_TOKEN": "x" * 32, "BASE_URL": "https://vaundro-abc.up.railway.app",
    }
    values = {k: resolved.get(k, v) for k, v in VAUNDRO["variables"].items() if k not in NOT_APP_SETTINGS}
    s = Settings(**{k.lower(): v for k, v in values.items()})
    assert s.database_url.startswith("postgresql+psycopg://")
    assert s.setup_token is not None and s.secret_key is not None
    assert s.allow_signup is False and s.transcribe == "off"
    assert s.base_url.startswith("https://")


def test_images_are_the_release_images():
    minor = minor_version()
    assert VAUNDRO["image"] == f"ghcr.io/launchtik/vaundro:{minor}"
    assert WORKER["image"] == f"ghcr.io/launchtik/vaundro:{minor}-transcribe"
    workflow = (ROOT / ".github" / "workflows" / "docker-image.yml").read_text()
    assert "type=semver,pattern={{major}}.{{minor}}" in workflow and 'suffix: "-transcribe"' in workflow


def test_app_serves_what_the_template_expects():
    assert VAUNDRO["start_command"] == ""  # the image's own command: migrations, then the app
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert f"--port {VAUNDRO['port']}" in dockerfile and "alembic upgrade head" in dockerfile
    assert VAUNDRO["variables"]["PORT"] == str(VAUNDRO["port"])
    from app.main import app
    assert VAUNDRO["healthcheck_path"] in {getattr(r, "path", None) for r in app.routes}
    cli = (ROOT / "app" / "cli.py").read_text()
    assert WORKER["start_command"] == "vaundro transcribe worker" and 'choices=("worker"' in cli
    assert WORKER["variables"]["TRANSCRIBE_MODEL_DIR"] == WORKER["volume"]


def test_docs_show_what_the_spec_says():
    maintainer = (ROOT / "docs" / "railway-template.md").read_text()
    assert env_block(VAUNDRO["variables"]) in maintainer
    assert env_block(WORKER["variables"]) in maintainer
    assert VAUNDRO["image"] in maintainer and WORKER["image"] in maintainer

    install = (ROOT / "docs" / "installation.md").read_text()
    # By hand there are no template functions, so the two secrets are placeholders there.
    by_hand = {**VAUNDRO["variables"], "SECRET_KEY": "PASTE_A_SECRET_HERE",
               "SETUP_TOKEN": "PASTE_ANOTHER_SECRET_HERE"}
    indented = lambda block: "\n".join("   " + line for line in block.splitlines())  # noqa: E731
    assert indented(env_block(by_hand)) in install
    assert indented(env_block(WORKER["variables"])) in install
    assert VAUNDRO["image"] in install and WORKER["image"] in install
    assert f"start command `{WORKER['start_command']}`" in install
    assert f"mount path `{WORKER['volume']}`" in install
