"""
Database initialization module
Creates and initializes the SQLite database with all required tables
"""

import sqlite3
import os
from datetime import datetime


def get_db_path():
    """Get the database file path"""
    data_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data')
    if not os.path.exists(data_dir):
        os.makedirs(data_dir)
    return os.path.join(data_dir, 'tile_index.db')


def init_database():
    """Initialize the database with all required tables"""
    db_path = get_db_path()
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    # Enable foreign keys
    cursor.execute("PRAGMA foreign_keys = ON")
    
    # Create branches table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS branches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            code TEXT NOT NULL UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    # Create products table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            tile_size TEXT NOT NULL,
            area_per_box REAL NOT NULL,
            pieces_per_box INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(name, tile_size)
        )
    """)
    
    # Create inventory table (branch-wise, product-wise, grade-wise)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            branch_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            grade TEXT NOT NULL CHECK(grade IN ('G1 Prime', 'G2 Standard', 'G3 Regular')),
            boxes INTEGER NOT NULL DEFAULT 0,
            loose_pieces INTEGER NOT NULL DEFAULT 0,
            rate_per_sqm REAL NOT NULL,
            rate_per_box REAL NOT NULL,
            rate_per_piece REAL NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE CASCADE,
            FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE,
            UNIQUE(branch_id, product_id, grade)
        )
    """)
    
    # Create invoices table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            branch_id INTEGER NOT NULL,
            invoice_number TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            customer_contact TEXT,
            invoice_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            subtotal REAL NOT NULL DEFAULT 0,
            discount REAL NOT NULL DEFAULT 0,
            grand_total REAL NOT NULL DEFAULT 0,
            paid_amount REAL NOT NULL DEFAULT 0,
            balance REAL NOT NULL DEFAULT 0,
            remarks TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE CASCADE,
            UNIQUE(branch_id, invoice_number)
        )
    """)

    # Create sanitary_products table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sanitary_products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_name TEXT NOT NULL,
            product_category TEXT NOT NULL,
            color TEXT NOT NULL,
            purchase_price REAL NOT NULL DEFAULT 0,
            sale_price REAL NOT NULL DEFAULT 0,
            sku TEXT NOT NULL UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(company_name, product_category, color)
        )
    """)

    # Create sanitary_inventory table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sanitary_inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            branch_id INTEGER NOT NULL,
            sanitary_product_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE CASCADE,
            FOREIGN KEY (sanitary_product_id) REFERENCES sanitary_products(id) ON DELETE CASCADE,
            UNIQUE(branch_id, sanitary_product_id)
        )
    """)

    # Create sanitary stock transaction table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sanitary_stock_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            branch_id INTEGER NOT NULL,
            sanitary_product_id INTEGER NOT NULL,
            transaction_type TEXT NOT NULL CHECK(transaction_type IN ('IN', 'OUT')),
            quantity INTEGER NOT NULL DEFAULT 0,
            transaction_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            notes TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT,
            FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE CASCADE,
            FOREIGN KEY (sanitary_product_id) REFERENCES sanitary_products(id) ON DELETE RESTRICT
        )
    """)
    
    # Create invoice_items table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS invoice_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL,
            product_id INTEGER,
            accessory_id INTEGER,
            sanitary_product_id INTEGER,
            tile_size TEXT,
            grade TEXT CHECK(grade IS NULL OR grade IN ('G1 Prime', 'G2 Standard', 'G3 Regular')),
            boxes INTEGER DEFAULT 0,
            loose_pieces INTEGER DEFAULT 0,
            rate_per_sqm REAL DEFAULT 0,
            rate_per_box REAL DEFAULT 0,
            rate_per_piece REAL DEFAULT 0,
            line_total REAL NOT NULL,
            FOREIGN KEY (invoice_id) REFERENCES invoices(id) ON DELETE CASCADE,
            FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE RESTRICT,
            FOREIGN KEY (accessory_id) REFERENCES accessories(id) ON DELETE RESTRICT,
            FOREIGN KEY (sanitary_product_id) REFERENCES sanitary_products(id) ON DELETE RESTRICT
        )
    """)
    
    # Create users table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('admin', 'employee')),
            branch_id INTEGER,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE SET NULL
        )
    """)
    
    # Create stock_transactions table (track Stock IN/OUT)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS stock_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            branch_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            grade TEXT NOT NULL CHECK(grade IN ('G1 Prime', 'G2 Standard', 'G3 Regular')),
            transaction_type TEXT NOT NULL CHECK(transaction_type IN ('IN', 'OUT')),
            boxes INTEGER NOT NULL DEFAULT 0,
            loose_pieces INTEGER NOT NULL DEFAULT 0,
            transaction_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            notes TEXT,
            dc_number TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT,
            FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE CASCADE,
            FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE RESTRICT
        )
    """)
    
    # Create activity_log table (comprehensive audit log)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS activity_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            user_role TEXT NOT NULL CHECK(user_role IN ('admin', 'employee')),
            branch_id INTEGER,
            branch_name TEXT,
            action_type TEXT NOT NULL,
            action_details TEXT,
            action_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            ip_address TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT
        )
    """)
    
    # Create accessories table (grouts, bonds, etc.)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS accessories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL CHECK(category IN ('Grout', 'Bond', 'Floor Waste', 'Spacer')),
            company TEXT NOT NULL,
            unit_price REAL NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(category, company)
        )
    """)
    
    # Create accessories_inventory table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS accessories_inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            branch_id INTEGER NOT NULL,
            accessory_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE CASCADE,
            FOREIGN KEY (accessory_id) REFERENCES accessories(id) ON DELETE CASCADE,
            UNIQUE(branch_id, accessory_id)
        )
    """)
    
    # Add accessory_id to invoice_items table (if column doesn't exist)
    try:
        cursor.execute("PRAGMA table_info(invoice_items)")
        columns = [col[1] for col in cursor.fetchall()]
        if 'accessory_id' not in columns:
            cursor.execute("ALTER TABLE invoice_items ADD COLUMN accessory_id INTEGER")
            # We also need to relax constraints on existing columns if possible, 
            # but SQLite ALTER TABLE is limited. The recreate method is safer for full schema changes.
        if 'sanitary_product_id' not in columns:
            cursor.execute("ALTER TABLE invoice_items ADD COLUMN sanitary_product_id INTEGER")
    except sqlite3.OperationalError:
        pass
    
    # Add user_id to invoices table (if column doesn't exist)
    try:
        # Check if column exists
        cursor.execute("PRAGMA table_info(invoices)")
        columns = [col[1] for col in cursor.fetchall()]
        if 'user_id' not in columns:
            cursor.execute("ALTER TABLE invoices ADD COLUMN user_id INTEGER")
            # Note: SQLite doesn't support adding foreign key constraints via ALTER TABLE
            # Foreign key will be enforced by application logic
    except sqlite3.OperationalError:
        # Column already exists, skip
        pass

    # Add remarks to existing local SQLite invoices tables.
    try:
        cursor.execute("PRAGMA table_info(invoices)")
        columns = [col[1] for col in cursor.fetchall()]
        if 'remarks' not in columns:
            cursor.execute("ALTER TABLE invoices ADD COLUMN remarks TEXT")
    except sqlite3.OperationalError:
        pass

    # Add dc_number to existing local SQLite stock transaction tables.
    # CREATE TABLE IF NOT EXISTS does not update already-created tables.
    try:
        cursor.execute("PRAGMA table_info(stock_transactions)")
        columns = [col[1] for col in cursor.fetchall()]
        if 'dc_number' not in columns:
            cursor.execute("ALTER TABLE stock_transactions ADD COLUMN dc_number TEXT")
    except sqlite3.OperationalError:
        pass
    
    # Create indexes for better performance
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_inventory_branch_product_grade ON inventory(branch_id, product_id, grade)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_invoices_branch_number ON invoices(branch_id, invoice_number)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_invoices_date ON invoices(invoice_date)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_invoice_items_invoice ON invoice_items(invoice_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_users_role ON users(role)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_stock_transactions_user ON stock_transactions(user_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_stock_transactions_date ON stock_transactions(transaction_date)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_stock_transactions_dc_number ON stock_transactions(dc_number)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_invoices_user ON invoices(user_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_activity_log_user ON activity_log(user_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_activity_log_date ON activity_log(action_date)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_activity_log_action ON activity_log(action_type)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_activity_log_branch ON activity_log(branch_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_accessories_category ON accessories(category)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_accessories_inventory_branch ON accessories_inventory(branch_id, accessory_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_sanitary_company_category_color ON sanitary_products(company_name, product_category, color)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_sanitary_inventory_branch ON sanitary_inventory(branch_id, sanitary_product_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_sanitary_transactions_date ON sanitary_stock_transactions(transaction_date)")
    
    # Insert default branches
    branches = [
        ('Tile Index – Korangi', 'TIK'),
        ('Tile Cera – Korangi', 'TCK'),
        ('Machi Mor', 'MM'),
        ('DHA', 'DHA')
    ]
    
    cursor.executemany("""
        INSERT OR IGNORE INTO branches (name, code) VALUES (?, ?)
    """, branches)
    
    # Insert default accessories (Grouts and Bonds)
    accessories = [
        # Grouts (name, category, company, unit_price)
        ('Grout', 'Grout', 'Shabir (White)', 400),
        ('Grout', 'Grout', 'Shabir (Almond)', 400),
        ('Grout', 'Grout', 'Shabir (Brown)', 400),
        ('Grout', 'Grout', 'Shabir (Marble Beige)', 400),
        ('Grout', 'Grout', 'Shabir (Sky Blue)', 400),
        ('Grout', 'Grout', 'Shabir (Inca Gold)', 400),
        ('Grout', 'Grout', 'Shabir (Smoke Grey)', 400),
        ('Grout', 'Grout', 'Shabir (Slate Grey)', 400),
        ('Grout', 'Grout', 'Shabir (Dark Grey)', 400),
        ('Grout', 'Grout', 'Shabir (Dark Brown)', 400),
        ('Grout', 'Grout', 'Shabir (Midnight Black)', 400),
        ('Grout', 'Grout', 'Strong (White)', 250),
        ('Grout', 'Grout', 'Strong (Ivory)', 250),
        ('Grout', 'Grout', 'Strong (Light Grey)', 250),
        ('Grout', 'Grout', 'Strong (Dark Grey)', 250),
        ('Grout', 'Grout', 'Strong (Light Brown)', 250),
        ('Grout', 'Grout', 'Strong (Dark Brown)', 250),
        ('Grout', 'Grout', 'Strong (Black)', 250),
        ('Grout', 'Grout', 'Strong (Sky Blue)', 250),
        ('Grout', 'Grout', 'Strong (Sage)', 250),
        # Bonds
        ('Bond', 'Bond', 'Shabir', 690),
        ('Bond', 'Bond', 'Stylo', 550),
        ('Bond', 'Bond', 'Sunny Star', 480),
        ('Bond', 'Bond', 'Elechem', 530),
        ('Bond', 'Bond', 'Ressichem', 580),
        # Floor Waste
        ('Floor Waste', 'Floor Waste', 'Heritage (Chrome)', 1700),
        ('Floor Waste', 'Floor Waste', 'Heritage (Black)', 2200),
        ('Floor Waste', 'Floor Waste', 'Heritage (White)', 1700),
        # Spacers
        ('Wall Spacer (1mm)', 'Spacer', 'Wall Spacer (1mm)', 100),
        ('Wall Spacer (1.5mm)', 'Spacer', 'Wall Spacer (1.5mm)', 100),
        ('Wall Spacer (2mm)', 'Spacer', 'Wall Spacer (2mm)', 100),
        ('Wall Spacer (3mm)', 'Spacer', 'Wall Spacer (3mm)', 100),
        ('Wall Spacer (4mm)', 'Spacer', 'Wall Spacer (4mm)', 100),
        ('Wall Spacer (5mm)', 'Spacer', 'Wall Spacer (5mm)', 100),
        ('Floor Spacer Male', 'Spacer', 'Floor Spacer Male (Standard)', 300),
        ('Floor Spacer Female (1mm)', 'Spacer', 'Floor Spacer Female (1mm)', 300),
        ('Floor Spacer Female (1.5mm)', 'Spacer', 'Floor Spacer Female (1.5mm)', 300),
        ('Floor Spacer Female (2mm)', 'Spacer', 'Floor Spacer Female (2mm)', 300),
        ('Floor Spacer Female (3mm)', 'Spacer', 'Floor Spacer Female (3mm)', 300),
        ('Floor Spacer Female (4mm)', 'Spacer', 'Floor Spacer Female (4mm)', 300),
        ('Floor Spacer Female (5mm)', 'Spacer', 'Floor Spacer Female (5mm)', 300),
    ]
    
    cursor.executemany("""
        INSERT OR IGNORE INTO accessories (name, category, company, unit_price) VALUES (?, ?, ?, ?)
    """, accessories)

    # Insert default sanitary catalog
    sanitary_companies = [
        ('Durr Ceramic', ['White', 'Off-White']),
        ('Sunny Ceramic', ['White', 'Off-White']),
        ('ACL Ceramic', ['White', 'Off-White']),
        ('UCI Ceramic', ['White', 'Off-White']),
        ('BONZ', ['White', 'Off-White']),
        ('ORIENT (Local)', ['White', 'Off-White', 'Blue', 'Grey', 'Pink', 'Black']),
    ]
    sanitary_categories = [
        '1 Piece Commode',
        '2 Piece Commode',
        'Vanity',
        '1 Piece Basin',
        'Basin Pedestal',
        'Corner Basin Pedestal',
        'WC',
    ]

    def make_sku(company, category, color):
        raw = f"{company}-{category}-{color}"
        cleaned = ''.join(ch if ch.isalnum() else '-' for ch in raw.upper())
        while '--' in cleaned:
            cleaned = cleaned.replace('--', '-')
        return cleaned.strip('-')

    sanitary_products = []
    for company, colors in sanitary_companies:
        for category in sanitary_categories:
            for color in colors:
                sanitary_products.append((company, category, color, 0, 0, make_sku(company, category, color)))

    cursor.executemany("""
        INSERT OR IGNORE INTO sanitary_products
            (company_name, product_category, color, purchase_price, sale_price, sku)
        VALUES (?, ?, ?, ?, ?, ?)
    """, sanitary_products)
    
    # Local SQLite administration is an explicit setup step.
    local_admin_password = os.environ.get("TILE_INDEX_LOCAL_ADMIN_PASSWORD")
    if local_admin_password:
        import hashlib

        password_hash = hashlib.sha256(local_admin_password.encode()).hexdigest()
        cursor.execute("""
            INSERT OR IGNORE INTO users (username, password_hash, role, is_active)
            VALUES (?, ?, ?, ?)
        """, ("musab", password_hash, "admin", 1))

    conn.commit()
    conn.close()
    return db_path


def get_connection():
    """Get a database connection"""
    db_path = get_db_path()
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

