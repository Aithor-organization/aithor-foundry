# Foundry refuses linked paths, and the macOS temp folder sits behind the /var -> /private/var link.
import os
import tempfile

tempfile.tempdir = os.environ['TMPDIR'] = os.path.realpath(tempfile.gettempdir())
