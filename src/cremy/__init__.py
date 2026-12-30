__version__ = "0.1.0"
__all__ = ["main", "__version__"]


def main():
    from cremy.cli import main as cli_main

    return cli_main()

