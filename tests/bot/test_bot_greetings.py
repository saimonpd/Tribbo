"""Textos de bienvenida."""

import pytest

from tribbo.bot.greetings import MAX_MESSAGE, greet

# Los IDs de Discord más largos: el peor caso para el límite de caracteres.
LONG_ID = 2**63 - 1


def test_one_person_gets_the_text_of_the_web():
    text, mentioned = greet([7], "Hola, {nombre}. Esto es {servidor}, {nombre}.", "La Tribu")
    assert text == "Hola, <@7>. Esto es La Tribu, <@7>."
    assert mentioned == [7]


@pytest.mark.parametrize("text", ["{nombre.__class__}", "{0}", "{", "100 % {otro}"])
def test_other_braces_are_left_alone(text):
    assert greet([7], text, "La Tribu")[0] == text


def test_the_server_name_is_not_a_template():
    assert greet([7], "{servidor}", "{nombre}")[0] == "{nombre}"


@pytest.mark.parametrize(
    ("people", "expected"),
    [
        (2, "<@1> y <@2>!"),
        (3, "<@1>, <@2> y <@3>!"),
        (10, "<@9> y <@10>!"),
        (11, "<@10> y 1 persona más!"),
        (24, "<@10> y 14 personas más!"),
    ],
)
def test_groups_mention_at_most_ten(people, expected):
    text, mentioned = greet(range(1, people + 1), "no se usa", "La Tribu")
    assert expected in text
    assert "La Tribu" in text
    assert mentioned == list(range(1, min(people, 10) + 1))


def test_a_huge_group_fits():
    text, _ = greet([LONG_ID] * 5000, "", "x" * 100)
    assert len(text) <= MAX_MESSAGE
    assert text.endswith("gusto.")


@pytest.mark.parametrize("padding", range(30))
def test_long_messages_are_cut_without_breaking_a_mention(padding):
    # 1000 caracteres es lo máximo que deja guardar la web.
    template = ("x" * padding + "{nombre}" * 125)[:1000]
    text, _ = greet([LONG_ID], template, "La Tribu")
    assert len(text) <= MAX_MESSAGE
    assert text.endswith(">…")
