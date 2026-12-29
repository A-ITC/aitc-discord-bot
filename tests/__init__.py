"""Expose Lambda's deployment import root during unittest discovery."""

import sys
from tests.support.paths import LAMBDA

sys.path.insert(0, str(LAMBDA))
