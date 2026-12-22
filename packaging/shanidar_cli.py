"""The packaged command line starts here."""
from shanidar import frozen

frozen.start()                      # first: this program is also the Python inside the sandbox

from shanidar.cli.main import main  # noqa: E402

if __name__ == "__main__":
    main()
