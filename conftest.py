"""Pytest root conftest.

Its presence at the repository root makes pytest add the root to sys.path,
so tests can import the app package (from app.main import app).
"""
