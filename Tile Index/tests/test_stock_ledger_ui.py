from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from desktop_client.api_client import ApiClient
from repositories.accessory_repository import AccessoryInventoryRepository
from repositories.inventory_repository import InventoryRepository
from repositories.sanitary_repository import SanitaryInventoryRepository
from scripts import import_sanitary_listing
from ui.stock_ledger_window import StockLedgerWindow, quantity


def test_quantities_keep_tile_pieces_and_whole_units():
    assert quantity(12, "tile", 5) == "2 bx + 2 pc"
    assert quantity(-1, "tile", 5) == "-(0 bx + 1 pc)"
    assert quantity(12, "accessory", 1) == "12"


def test_pagination_reuses_the_applied_filters():
    view = SimpleNamespace(
        applied_filters={"category": "tile", "product_id": 5, "branch_id": 2, "newest": "false"},
        offset=100, refresh_page=Mock(),
    )
    StockLedgerWindow.page_by(view, 1)
    view.refresh_page.assert_called_once_with(view.applied_filters, 200)


def test_download_keeps_binary_workbook_and_authorization():
    content = bytes([80, 75, 3, 4, 128])
    with patch("desktop_client.api_client.urllib.request.urlopen") as urlopen:
        urlopen.return_value.__enter__.return_value.read.return_value = content
        client = ApiClient("https://example.invalid", token="local-test")
        assert client.download("/stock-ledger/export?category=tile") == content
        request = urlopen.call_args.args[0]
        assert request.get_header("Authorization") == "Bearer local-test"


@pytest.mark.parametrize("writer,args", [
    (InventoryRepository.create_or_update, (None,)),
    (InventoryRepository.update_stock, (1, 1, "G1 Prime", 1, 0)),
    (AccessoryInventoryRepository.create_or_update, (1, 1, 3)),
    (SanitaryInventoryRepository.create_or_update, (1, 1, 3)),
])
def test_signed_in_desktop_cannot_bypass_recorded_stock_api(writer, args):
    with patch("desktop_client.session.current_token", "local-test"):
        with pytest.raises(ValueError, match="recorded stock in/out"):
            writer(*args)


def test_retired_sanitary_import_rejects_commit_before_opening_workbook(capsys):
    with patch("sys.argv", ["import_sanitary_listing", "missing.xlsx", "--commit"]):
        with pytest.raises(SystemExit, match="2"):
            import_sanitary_listing.main()
    assert "replacement import is retired" in capsys.readouterr().err
