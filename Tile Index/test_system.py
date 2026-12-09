"""
Test script to verify all system components work correctly
"""

import sys
import traceback
import os
import tempfile
from secrets import token_urlsafe
from unittest.mock import patch


_TEST_DATA_DIR = None


def assert_local_test_database():
    database_url = os.environ.get("DATABASE_URL", "")
    if not database_url:
        return
    normalized = database_url.lower()
    local_markers = ("sqlite://", "localhost", "127.0.0.1", "::1")
    if not any(marker in normalized for marker in local_markers):
        raise RuntimeError(f"Refusing to run tests with non-local DATABASE_URL: {database_url}")


def force_scratch_sqlite_database():
    global _TEST_DATA_DIR
    _TEST_DATA_DIR = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    scratch_db = os.path.join(_TEST_DATA_DIR.name, "tile_index_test.db")

    import database.init_db as init_db

    def scratch_path():
        return scratch_db

    init_db.get_db_path = scratch_path

    for module_name in (
        "repositories.branch_repository",
        "repositories.user_repository",
        "repositories.product_repository",
        "repositories.inventory_repository",
        "repositories.stock_transaction_repository",
        "repositories.sanitary_repository",
    ):
        module = sys.modules.get(module_name)
        if module and hasattr(module, "get_connection"):
            module.get_connection = init_db.get_connection

def test_database():
    """Test database initialization"""
    print("Testing database initialization...")
    try:
        from database.init_db import init_database
        db_path = init_database()
        print(f"DATABASE: OK - {db_path}")
        return True
    except Exception as e:
        print(f"DATABASE: FAILED - {e}")
        traceback.print_exc()
        return False

def test_auth():
    """Test authentication service"""
    print("\nTesting authentication service...")
    try:
        from services.auth_service import AuthenticationService
        from repositories.user_repository import UserRepository
        
        password = os.environ.get("TILE_INDEX_LOCAL_ADMIN_PASSWORD")
        if not password:
            print("AUTH: FAIL - No smoke-test credential configured")
            return False

        # Check the admin seeded into the test SQLite database.
        user = UserRepository.get_by_username('musab')
        if user:
            print(f"AUTH: OK - Default admin user found: {user.username}")
            # Test login
            try:
                logged_user = AuthenticationService.login('musab', password)
                print(f"LOGIN: OK - Login successful: {logged_user.username} ({logged_user.role})")
            except Exception as e:
                print(f"LOGIN: FAILED - {e}")
                return False
        else:
            print("AUTH: FAILED - Default admin user not found")
            return False
        return True
    except Exception as e:
        print(f"AUTH: ERROR - {e}")
        traceback.print_exc()
        return False

def test_imports():
    """Test all module imports"""
    print("\nTesting module imports...")
    modules = [
        'ui.login_window',
        'ui.main_window',
        'ui.inventory_window',
        'ui.invoice_window',
        'ui.sanitary_window',
        'ui.user_management_window',
        'ui.report_window',
        'ui.invoice_search_window',
        'services.inventory_service',
        'services.invoice_service',
        'services.sanitary_service',
        'services.report_service',
        'repositories.user_repository',
        'repositories.sanitary_repository',
        'repositories.stock_transaction_repository',
    ]
    
    failed = []
    for module in modules:
        try:
            __import__(module)
            print(f"IMPORT: OK - {module}")
        except Exception as e:
            print(f"IMPORT: FAILED - {module}: {e}")
            failed.append(module)
    
    return len(failed) == 0

def test_branches():
    """Test branch repository"""
    print("\nTesting branches...")
    try:
        from repositories.branch_repository import BranchRepository
        branches = BranchRepository.get_all()
        print(f"BRANCH: OK - Found {len(branches)} branches")
        for branch in branches:
            print(f"  - {branch.name} ({branch.code})")
        return len(branches) > 0
    except Exception as e:
        print(f"BRANCH: ERROR - {e}")
        traceback.print_exc()
        return False

def main():
    """Run all tests"""
    assert_local_test_database()
    force_scratch_sqlite_database()

    print("=" * 60)
    print("Tile Index System - Component Test")
    print("=" * 60)
    
    with patch.dict(os.environ, {"TILE_INDEX_LOCAL_ADMIN_PASSWORD": token_urlsafe(24)}):
        results = []
        results.append(("Database", test_database()))
        results.append(("Branches", test_branches()))
        results.append(("Imports", test_imports()))
        results.append(("Authentication", test_auth()))


    print("\n" + "=" * 60)
    print("Test Results Summary")
    print("=" * 60)
    
    all_passed = True
    for name, result in results:
        status = "PASS" if result else "FAIL"
        symbol = "[OK]" if result else "[FAIL]"
        print(f"{symbol} {name}: {status}")
        if not result:
            all_passed = False
    
    print("=" * 60)
    if all_passed:
        print("SYSTEM STATUS: OK - All tests passed! System is ready to use.")
        print("\nTo start the application, run: python main.py")
    else:
        print("SYSTEM STATUS: FAILED - Some tests failed. Please check the errors above.")
    print("=" * 60)
    
    return all_passed

if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)

