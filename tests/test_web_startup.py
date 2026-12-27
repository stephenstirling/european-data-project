"""The web container must run its startup files from ./web, or deploys miss them."""
import os
import subprocess

from conftest import ROOT

WEB = os.path.join(ROOT, "web")


def test_compose_runs_the_mounted_startup_script():
    with open(os.path.join(ROOT, "docker-compose.yml"), encoding="utf-8") as fh:
        compose = fh.read()
    assert 'entrypoint: ["/bin/sh", "/srv/static/tls-entrypoint.sh"]' in compose
    assert "- ./web:/srv/static:ro" in compose


def test_startup_script_uses_the_files_beside_it():
    with open(os.path.join(WEB, "tls-entrypoint.sh"), encoding="utf-8") as fh:
        script = fh.read()
    assert 'TEMPLATE_DIR="$HERE/templates"' in script
    assert 'sh "$HERE/csp-hashes.sh"' in script
    assert "cp /etc/nginx/templates/" not in script


def test_startup_scripts_parse():
    """A syntax error here would stop the site from starting after a deploy."""
    for name in ("tls-entrypoint.sh", "csp-hashes.sh"):
        subprocess.run(["sh", "-n", os.path.join(WEB, name)], check=True)
