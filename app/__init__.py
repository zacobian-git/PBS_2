"""
Prakash Invoice System - Advanced POS & Billing Module
Enterprise-grade business management suite with 10 advanced features
"""

__author__ = "Prakash Systems"

from .version import VERSION as __version__
from .main import create_app, get_db_connection, init_database, main

__all__ = ["create_app", "main", "init_database", "get_db_connection"]
