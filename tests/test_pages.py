"""Menú, pie y páginas públicas."""

# Los fixtures importados de test_login se reciben como parámetros: no es una redefinición.
# ruff: noqa: F811

import re

import pytest
from test_login import ADMIN_ROLE, fake, log_in, web  # noqa: F401

PUBLIC_PAGES = ["/", "/sorteos", "/directos", "/privacidad"]


def links(page: str, region: str) -> list[str]:
    """Enlaces de la cabecera (header) o del pie (footer)."""
    return re.findall(r'href="([^"]+)"', re.search(rf"<{region}.*?</{region}>", page, re.S)[0])


@pytest.mark.parametrize("path", PUBLIC_PAGES)
async def test_public_pages_have_menu_and_footer(web, path):
    response = await web.get(path)
    assert response.status_code == 200
    assert {"/", "/sorteos", "/directos"} <= set(links(response.text, "header"))
    footer = links(response.text, "footer")
    assert {"/privacidad", "https://www.twitch.tv/canal"} <= set(footer)
    assert response.text.count("<h1>") == 1


@pytest.mark.parametrize("path", PUBLIC_PAGES)
async def test_every_internal_link_works(web, path):
    page = (await web.get(path)).text
    for link in set(re.findall(r'<a[^>]+href="(/[^"]*)"', page)):
        assert (await web.get(link)).status_code in {200, 303}, link


async def test_menu_marks_the_current_page(web):
    page = (await web.get("/sorteos")).text
    header = re.search(r"<header.*?</header>", page, re.S)[0]
    assert re.findall(r'href="([^"]+)" aria-current="page"', header) == ["/sorteos"]


@pytest.mark.parametrize(("roles", "visible"), [([ADMIN_ROLE], True), ([], False)])
async def test_only_admins_see_the_panel_in_the_menu(web, fake, roles, visible):
    fake.roles = roles
    await log_in(web)
    for path in PUBLIC_PAGES:
        assert ("/admin" in links((await web.get(path)).text, "header")) == visible


@pytest.fixture(autouse=True)
def database(web, sessions):
    web._transport.app.state.sessions = sessions
