"""Products bought in one unit and stocked in another must not take a bare number."""

import pytest

from grocy_mcp.core.recipes import recipe_add_ingredient, recipe_create, recipe_create_by_name
from grocy_mcp.core.shopping import (
    shopping_list_add,
    shopping_list_set_amount,
    shopping_list_update,
    shopping_list_view,
)
from grocy_mcp.core.stock import (
    stock_add,
    stock_consume,
    stock_inventory,
    stock_open,
    stock_overview,
)
from grocy_mcp.core.workflows import (
    workflow_match_products_preview_data,
    workflow_shopping_reconcile_preview_data,
    workflow_stock_intake_apply,
)
from grocy_mcp.exceptions import GrocyValidationError

PIECE, OUNCE, GRAM, PACK = 2, 5, 6, 3
TOFU, MAYO = 10, 20


class FakeGrocy:
    """Tofu is bought by the piece (14 oz) and stocked in ounces; mayo is simply counted."""

    def __init__(self):
        self.calls = []
        self.tables = {
            "products": [
                {"id": TOFU, "name": "Tofu", "qu_id_stock": OUNCE, "qu_id_purchase": PIECE},
                {"id": MAYO, "name": "Mayo", "qu_id_stock": PIECE, "qu_id_purchase": PIECE},
            ],
            "quantity_units": [
                {"id": PIECE, "name": "Piece", "name_plural": "Pieces"},
                {"id": PACK, "name": "Pack", "name_plural": "Packs"},
                {"id": OUNCE, "name": "Ounce", "name_plural": "Ounces"},
                {"id": GRAM, "name": "Gram", "name_plural": "Grams"},
            ],
            "quantity_unit_conversions_resolved": [
                {"product_id": TOFU, "from_qu_id": PIECE, "to_qu_id": OUNCE, "factor": 14},
                {"product_id": TOFU, "from_qu_id": GRAM, "to_qu_id": OUNCE, "factor": 0.035274},
                {"product_id": TOFU, "from_qu_id": OUNCE, "to_qu_id": PIECE, "factor": 1 / 14},
            ],
            "shopping_list": [{"id": 7, "product_id": TOFU, "amount": 28, "shopping_list_id": 1}],
            "product_barcodes": [],
            "recipes": [{"id": 1, "name": "Stir fry"}],
        }

    async def get_objects(self, entity, query=None):
        return [dict(row) for row in self.tables[entity]]

    async def get_shopping_list(self, list_id=1):
        return await self.get_objects("shopping_list")

    async def get_stock(self):
        return [{"product_id": TOFU, "amount": 28, "product": {"name": "Tofu"}}]

    async def create_object(self, entity, data):
        self.calls.append((entity, data))
        return 99

    def __getattr__(self, name):
        async def record(*args, **kwargs):
            self.calls.append((name, args, kwargs) if kwargs else (name, args))
            return 99

        return record


@pytest.fixture
def grocy():
    return FakeGrocy()


@pytest.mark.parametrize(
    ("amount", "unit", "ounces"),
    [(2, "package", 28), (2, "Packages", 28), (2, "pieces", 28), (8, "oz", 8), (3, "Ounces", 3)],
)
async def test_add_converts_to_the_stock_unit(grocy, amount, unit, ounces):
    result = await stock_add(grocy, str(TOFU), amount, unit=unit)
    assert grocy.calls == [("add_stock", (TOFU, ounces))]
    assert "Ounces" in result and "package" in result


async def test_weights_convert_through_grocys_factor(grocy):
    await stock_consume(grocy, str(TOFU), 100, unit="g")
    assert grocy.calls == [("consume_stock", (TOFU, 3.5274))]


@pytest.mark.parametrize(
    "call",
    [
        lambda g: stock_add(g, str(TOFU), 2),
        lambda g: stock_consume(g, str(TOFU), 2),
        lambda g: stock_inventory(g, str(TOFU), 2),
        lambda g: stock_open(g, str(TOFU), 2),
        lambda g: shopping_list_add(g, str(TOFU), 2),
        lambda g: shopping_list_set_amount(g, 7, 2),
        lambda g: shopping_list_update(g, 7, {"amount": 2}),
        lambda g: recipe_add_ingredient(g, "1", str(TOFU), 2),
        lambda g: recipe_create(g, "New", ingredients=[{"product_id": TOFU, "amount": 2}]),
        lambda g: workflow_stock_intake_apply(g, [{"product_id": TOFU, "amount": 2}]),
        lambda g: workflow_shopping_reconcile_preview_data(g, [{"product_id": TOFU, "amount": 2}]),
    ],
)
async def test_a_bare_number_is_refused_and_nothing_changes(grocy, call):
    with pytest.raises(GrocyValidationError, match="1 Piece = 14 Ounces"):
        await call(grocy)
    assert grocy.calls == []


async def test_unknown_unit_lists_the_usable_ones(grocy):
    with pytest.raises(GrocyValidationError, match="Ounce, Piece, Gram, package"):
        await stock_add(grocy, str(TOFU), 2, unit="packs")
    assert grocy.calls == []


async def test_counted_products_work_as_before(grocy):
    await stock_add(grocy, str(MAYO), 2)
    await stock_consume(grocy, str(MAYO), 1, unit="piece")
    assert grocy.calls == [("add_stock", (MAYO, 2)), ("consume_stock", (MAYO, 1))]
    with pytest.raises(GrocyValidationError):
        await stock_add(grocy, str(MAYO), 2, unit="oz")


async def test_no_amount_means_one_package(grocy):
    await shopping_list_add(grocy, str(TOFU))
    await stock_open(grocy, str(MAYO))
    await recipe_add_ingredient(grocy, "1", str(TOFU))
    assert grocy.calls[0] == ("add_shopping_list_item", (TOFU, 14, 1, None))
    assert grocy.calls[1] == ("open_stock", (MAYO, 1))
    assert grocy.calls[2][1]["amount"] == 14


async def test_inventory_zero_needs_no_unit(grocy):
    await stock_inventory(grocy, str(TOFU), 0)
    assert grocy.calls == [("inventory_stock", (TOFU, 0))]


async def test_shopping_update_converts_and_drops_the_unit(grocy):
    data = {"amount": 1, "unit": "package", "note": "firm"}
    await shopping_list_update(grocy, 7, data)
    assert grocy.calls == [("update_shopping_list_item", (7, {"amount": 14, "note": "firm"}))]
    assert data["unit"] == "package"  # the caller's dict is left alone


async def test_batch_with_one_ambiguous_item_adds_nothing(grocy):
    items = [{"product_id": MAYO, "amount": 1}, {"product_id": TOFU, "amount": 1}]
    with pytest.raises(GrocyValidationError):
        await workflow_stock_intake_apply(grocy, items)
    assert grocy.calls == []
    items[1]["unit"] = "package"
    result = await workflow_stock_intake_apply(grocy, items)
    assert grocy.calls == [("add_stock", (MAYO, 1)), ("add_stock", (TOFU, 14))]
    assert "14 Ounces (1 package)" in result


async def test_preview_says_when_a_unit_is_needed(grocy):
    tofu, mayo = await workflow_match_products_preview_data(
        grocy, [{"label": "Tofu", "quantity": 2}, {"label": "Mayo"}]
    )
    assert "package" in tofu["units_note"] and "units_note" not in mayo


async def test_reconcile_works_in_stock_units(grocy):
    (item,) = await workflow_shopping_reconcile_preview_data(
        grocy, [{"product_id": TOFU, "amount": 1, "unit": "package"}]
    )
    assert item["purchased_amount"] == 14
    assert item["actions"][0]["new_amount"] == 14


async def test_recipe_by_name_reports_the_ingredient_that_needs_a_unit(grocy):
    ingredients = [{"product": str(TOFU), "amount": 2}, {"product": str(MAYO), "amount": 1}]
    result = await recipe_create_by_name(grocy, "New", ingredients=ingredients)
    assert "1 ingredient" in result and "Failed ingredients" in result


async def test_listings_name_units(grocy):
    assert "28 Ounces (2 packages)" in await stock_overview(grocy)
    assert "28 Ounces (2 packages)" in await shopping_list_view(grocy)
