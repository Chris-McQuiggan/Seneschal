"""A recipe's amounts, times and temperatures as they are read out."""

from __future__ import annotations

import pytest

from seneschal.api import amounts


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("½ cup flour", "half a cup flour"),
        ("½ onion", "half an onion"),
        ("1/2 of the dough", "half of the dough"),
        ("1½ cups flour", "1 and a half cups flour"),
        ("1 ¹/₂ tbsp olive oil", "1 and a half tablespoons olive oil"),
        ("¹/₄ teaspoon salt", "a quarter of a teaspoon salt"),
        ("¾ cup sugar", "three quarters of a cup sugar"),
        ("2 ²/₃ cups oats", "2 and two thirds cups oats"),
        ("½ cups milk", "half cups milk"),
        ("3/8 inch dice", "3/8 inch dice"),
        ("¼ inch slices", "a quarter inch slices"),
        ("200g flour", "200 grams flour"),
        ("1 kg potatoes", "1 kilogram potatoes"),
        ("0.5 l milk", "0.5 litre milk"),
        ("1.5 L stock", "1.5 litres stock"),
        ("4 fl oz cream", "4 fluid ounces cream"),
        ("1 tbsp. sugar", "1 tablespoon sugar"),
        ("1/2 lb butter", "half a pound butter"),
        ("400g tin tomatoes", "400 gram tin tomatoes"),
        ("1 (400g) tin beans", "1 (400 gram) tin beans"),
        ("2 x 400g tins tomatoes", "two 400 gram tins tomatoes"),
        ("5cm piece ginger", "5 centimetre piece ginger"),
        ("1-2 tsp chilli", "1 to 2 teaspoons chilli"),
        ("3\u20134 cloves garlic", "3 to 4 cloves garlic"),
        ("400g/14oz chicken", "400 grams or 14 ounces chicken"),
        ("a 9in tin", "a 9 inch tin"),
        ("  salt   to taste ", "salt to taste"),
        ("12 lasagne sheets", "12 lasagne sheets"),
        ("1-1/2 cups flour", "1 and a half cups flour"),
        ("½-¾ cup milk", "half to three quarters of a cup milk"),
        ("2cm/¾in cubes", "2 centimetres or three quarters inch cubes"),
        ("2 C flour", "2 C flour"),
        # A unit that its cookbook only has in the singular.
        ("500 gram beef mince", "500 grams beef mince"),
        ("4 ¹/₂ cup milk", "4 and a half cups milk"),
        ("1 clove garlic", "1 clove garlic"),
        ("400 gram tin tomatoes", "400 gram tin tomatoes"),
    ],
)
def test_ingredients(written: str, said: str) -> None:
    assert amounts.in_full(written) == said


@pytest.mark.parametrize(
    ("written", "said"),
    [
        ("Simmer for 20-25 min. Then cool.", "Simmer for 20 to 25 minutes. Then cool."),
        ("Bake for 1 hr 30 mins.", "Bake for 1 hour 30 minutes."),
        ("Cook for 1½ hrs, covered.", "Cook for 1 and a half hours, covered."),
        ("Rest it 30 secs.", "Rest it 30 seconds."),
        ("Add 50 g. Stir well.", "Add 50 grams. Stir well."),
        ("Mix 2 in a bowl.", "Mix 2 in a bowl."),
        ("Heat the oven to 200°C.", "Heat the oven to 200 degrees."),
        ("Heat it to 63 °c", "Heat it to 63 degrees"),
        ("Bake at 350°F", "Bake at 350 degrees Fahrenheit"),
        (
            "Heat the oven to 200C/180C fan/gas 6.",
            "Heat the oven to 200 degrees or 180 degrees fan or gas 6.",
        ),
        ("Chop 2 onions and/or a leek.", "Chop 2 onions and/or a leek."),
        ("Butter a 2 litre dish.", "Butter a 2 litre dish."),
    ],
)
def test_steps(written: str, said: str) -> None:
    assert amounts.in_full(written) == said
