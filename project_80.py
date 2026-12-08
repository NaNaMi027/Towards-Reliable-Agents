"""Run the original 80-question benchmark."""
import sys
from project_100 import main

if __name__ == "__main__":
    if "--count" not in sys.argv:
        sys.argv.extend(["--count", "80"])
    main()
