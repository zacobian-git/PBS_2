"""
Compatibility entrypoint for the unified Flask application.
"""

try:
    from .main import ACTUAL_PORT, create_app
except ImportError:
    from main import ACTUAL_PORT, create_app


app = create_app()


def run():
    """Run the shared application without opening a browser."""
    app.run(debug=False, host='127.0.0.1', port=ACTUAL_PORT, use_reloader=False)


if __name__ == '__main__':
    run()
