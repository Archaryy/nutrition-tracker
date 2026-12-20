"""The daily target calculator on the Target page (Mifflin-St Jeor)."""
import pytest

from main import suggest_targets

MAN = dict(sex="m", age=30, weight=70, height=175)    # BMR = 700 + 1093.75 - 150 + 5 = 1648.75


def test_maintain_is_bmr_times_activity():
    t = suggest_targets(**MAN, activity=1.55, goal="maintain")
    assert t["tdee"] == 2556            # 1648.75 x 1.55 = 2555.6
    assert t["kcal"] == 2556
    assert t["protein"] == 84           # 1.2 g per kg


def test_lose_takes_500_off():
    t = suggest_targets(**MAN, activity=1.55, goal="lose")
    assert t["kcal"] == 2056            # 2555.6 - 500
    assert t["protein"] == 112          # 1.6 g per kg


def test_lose_never_goes_below_bmr():
    # woman, 60 y, 51 kg, 152 cm: BMR = 510 + 950 - 300 - 161 = 999, and 999 x 1.2 - 500 = 698.8
    t = suggest_targets("f", 60, 51, 152, 1.2, "lose")
    assert t["kcal"] == 999


def test_gain_adds_300():
    t = suggest_targets(**MAN, activity=1.55, goal="gain")
    assert t["kcal"] == 2856            # 2555.6 + 300
    assert t["protein"] == 126          # 1.8 g per kg


@pytest.mark.parametrize("goal", ["lose", "maintain", "gain"])
def test_macros_add_up_to_the_calories(goal):
    t = suggest_targets(**MAN, activity=1.375, goal=goal)
    from_macros = 4 * t["protein"] + 4 * t["carbs"] + 9 * t["fat"]
    assert abs(from_macros - t["kcal"]) <= 10       # only rounding differs
