import pytest


@pytest.mark.parametrize("url,ctype", [("/", "text/html"), ("/console/", "text/html"),
                                       ("/ui/app.css", "text/css"), ("/ui/core.js", "text/javascript")])
def test_ui_files_are_served(client, url, ctype):
    r = client.get(url)
    assert r.status_code == 200 and r["Content-Type"].startswith(ctype)


@pytest.mark.parametrize("name", ["settings.py", "..%2Fsettings.py", "user.html.bak", "nope.js"])
def test_ui_asset_allow_list_blocks_everything_else(client, name):
    assert client.get(f"/ui/{name}").status_code == 404


def test_pages_reference_only_existing_assets(client):
    for page in ("/", "/console/"):
        html = client.get(page).content.decode()
        assert "/ui/app.css" in html and "/ui/core.js" in html
