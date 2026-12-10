"""python -m ecoroute_ml: run the traffic worker (same as python -m ecoroute_ml.worker)."""
import sys

from .worker import configure_logging, main

configure_logging()
sys.exit(main())
