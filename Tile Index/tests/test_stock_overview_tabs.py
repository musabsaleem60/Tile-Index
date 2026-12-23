import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ui.inventory_window import InventoryWindow
from ui.stock_overview_window import StockOverviewWindow


class StockOverviewTabTests(unittest.TestCase):
    def test_stocked_grade_is_labelled_when_the_rate_is_missing(self):
        window = SimpleNamespace(
            active_tab="tiles", rows_by_iid={}, tree=Mock(), status_label=Mock(),
            tiles=[{"product": "Ivory tile", "grade": "G3 Regular", "rate_missing": True}],
            accessories=[], sanitary=[], loose_pcs=[], master_sanitary=[],
            format_int=lambda value: value or 0, clear_breakdown=Mock(),
        )
        window.tree.get_children.return_value = []
        StockOverviewWindow.populate_table(window)
        self.assertEqual(window.tree.insert.call_args.kwargs["values"][2], "G3 Regular (rate missing)")

    def test_each_tab_switch_reconfigures_and_refreshes_live_data(self):
        calls = []
        window = SimpleNamespace(
            active_tab=None,
            configure_for_tab=lambda: calls.append(("configure", window.active_tab)),
            refresh_data=lambda: calls.append(("refresh", window.active_tab)),
        )

        for label, item_type in (
            ("Accessories", "accessories"),
            ("Sanitary", "sanitary"),
            ("Loose Pcs", "loose_pcs"),
            ("Master Sanitary", "master_sanitary"),
            ("Tiles", "tiles"),
        ):
            calls.clear()
            StockOverviewWindow.on_tab_change(window, label)
            self.assertEqual(window.active_tab, item_type)
            self.assertEqual(calls, [("configure", item_type), ("refresh", item_type)])

    @patch("ui.stock_overview_window.api_client.get")
    def test_default_and_show_all_counts_follow_active_tab(self, get):
        def response(url):
            include_zero = "include_zero=true" in url
            if "item_type=accessories" in url:
                count = 84 if include_zero else 39
                return {"branches": [], "tiles": [], "accessories": [{"id": n} for n in range(count)], "sanitary": []}
            if "item_type=sanitary" in url:
                count = 214 if include_zero else 110
                return {"branches": [], "tiles": [], "accessories": [], "sanitary": [{"id": n} for n in range(count)]}
            if "item_type=loose_pcs" in url:
                count = 29 if include_zero else 25
                return {"branches": [], "tiles": [], "accessories": [], "sanitary": [], "loose_pcs": [{"id": n} for n in range(count)]}
            if "item_type=master_sanitary" in url:
                count = 4 if include_zero else 3
                return {"branches": [], "tiles": [], "accessories": [], "sanitary": [], "master_sanitary": [{"id": n} for n in range(count)]}
            count = 10 if include_zero else 5
            return {"branches": [], "tiles": [{"id": n} for n in range(count)], "accessories": [], "sanitary": []}

        get.side_effect = response
        show_all = SimpleNamespace(value=False, get=lambda: show_all.value)
        window = SimpleNamespace(
            active_tab="accessories",
            show_all_var=show_all,
            search_var=SimpleNamespace(get=lambda: ""),
            grade_var=SimpleNamespace(get=lambda: "All"),
            category_var=SimpleNamespace(get=lambda: "All"),
            selected_branch_id=lambda: None,
            update_branch_filter=lambda: None,
            populate_table=lambda: None,
            branches=[], tiles=[], accessories=[], sanitary=[], loose_pcs=[], master_sanitary=[],
        )

        StockOverviewWindow.refresh_data(window)
        self.assertEqual(len(window.accessories), 39)
        window.active_tab = "sanitary"
        StockOverviewWindow.refresh_data(window)
        self.assertEqual(len(window.sanitary), 110)
        window.active_tab = "loose_pcs"
        StockOverviewWindow.refresh_data(window)
        self.assertEqual(len(window.loose_pcs), 25)
        window.active_tab = "master_sanitary"
        StockOverviewWindow.refresh_data(window)
        self.assertEqual(len(window.master_sanitary), 3)
        window.active_tab = "tiles"
        StockOverviewWindow.refresh_data(window)
        self.assertEqual(len(window.tiles), 5)

        show_all.value = True
        window.active_tab = "accessories"
        StockOverviewWindow.refresh_data(window)
        self.assertEqual(len(window.accessories), 84)
        window.active_tab = "sanitary"
        StockOverviewWindow.refresh_data(window)
        self.assertEqual(len(window.sanitary), 214)
        window.active_tab = "loose_pcs"
        StockOverviewWindow.refresh_data(window)
        self.assertEqual(len(window.loose_pcs), 29)
        window.active_tab = "master_sanitary"
        StockOverviewWindow.refresh_data(window)
        self.assertEqual(len(window.master_sanitary), 4)
        window.active_tab = "tiles"
        StockOverviewWindow.refresh_data(window)
        self.assertEqual(len(window.tiles), 10)


class TileRateWarningTests(unittest.TestCase):
    @patch("ui.inventory_window.is_api_authenticated", return_value=True)
    @patch("ui.inventory_window.api_client.get")
    @patch("ui.inventory_window.messagebox.askyesno", return_value=False)
    def test_stock_in_warns_for_the_selected_grade_and_honours_cancel(self, ask, get, _authenticated):
        product = SimpleNamespace(id=10, name="Ivory tile", tile_size="12x24")
        get.return_value = {"item": {"rate_missing": True}}
        self.assertFalse(InventoryWindow.confirm_stock_in_rate(None, product, "G3 Regular"))
        self.assertIn("grade=G3+Regular", get.call_args.args[0])
        self.assertIn("Ivory tile (12x24, G3 Regular)", ask.call_args.args[1])

        ask.reset_mock()
        get.return_value = {"item": {"rate_per_box": 150, "rate_per_piece": 30, "rate_source": "override"}}
        self.assertTrue(InventoryWindow.confirm_stock_in_rate(None, product, "G3 Regular"))
        ask.assert_not_called()

    @patch("ui.inventory_window.is_api_authenticated", return_value=True)
    @patch("ui.inventory_window.api_client.get")
    @patch("ui.inventory_window.messagebox.askyesno", return_value=True)
    def test_product_setup_names_the_missing_grades(self, ask, get, _authenticated):
        get.return_value = {"tile_size": "12x24", "size_exists": True, "missing_grades": ["G3 Regular"]}
        self.assertTrue(InventoryWindow.confirm_rate_card_exists(None, "12 X 24"))
        self.assertIn("Missing rates: G3 Regular", ask.call_args.args[1])
        self.assertIn("product rate override", ask.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
