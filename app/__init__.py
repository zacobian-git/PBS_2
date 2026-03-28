"""
Prakash Invoice System - Advanced POS & Billing Module
Enterprise-grade business management suite with 10 advanced features
"""

__version__ = "2.0.0"
__author__ = "Prakash Systems"

from .main import create_app, get_db_connection, init_database, main

__all__ = ["create_app", "main", "init_database", "get_db_connection"]
