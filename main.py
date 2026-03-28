#!/usr/bin/env python3
#!/usr/bin/env python3
"""
Prakash Invoice System - Advanced POS & Billing System
Complete business management suite with 10 advanced features

Usage:
    python main.py

Features:
    ✅ Full-featured Invoice/POS System
    ✅ Advanced Discounts & Promotions
    ✅ Customer Loyalty Program
    ✅ Barcode Scanning
    ✅ Multi-location Support
    ✅ User Roles & Permissions
    ✅ Recurring Subscriptions
    ✅ Expense & Budget Tracking
    ✅ Purchase Orders
    ✅ Returns & Refunds
    ✅ Advanced Analytics & Reporting

Installation:
    pip install -r requirements.txt

Run:
    python main.py
"""

import os
import sys
import subprocess

# Ensure requirements are installed
def install_requirements():
    """Install required packages if not present"""
    try:
        import flask
        import flask_cors
        import cryptography
    except ImportError:
        print("📦 Installing dependencies...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"])

if __name__ == '__main__':
    install_requirements()
    
    # Add app directory to path
    app_dir = os.path.join(os.path.dirname(__file__), 'app')
    sys.path.insert(0, app_dir)
    
    # Import and run main application from app module
    os.chdir(app_dir)
    from app import main as app_main
    
    try:
        app_main()
    except KeyboardInterrupt:
        print("\n\n✅ Server stopped")
        sys.exit(0)
    except Exception as e:
        print(f"ERROR: {e}")
        sys.exit(1)
