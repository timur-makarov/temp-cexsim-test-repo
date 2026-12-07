"""Go's safe fixes, on the packages of the files a change touches (rail docs languages).

    python3 "$RAIL_ENGINE/sensors/golangci-fix.py" {files}

golangci-lint is given the folders of the files, never the files. Files of two folders it refuses, and files of
one folder it takes for a package outside the module, whose Go version is the newest: `modernize` then writes
code the module's `go` line does not allow. A folder is a package of the module, and the fixes keep to its
version. What they change in a package's other files Rail's fix step puts back.

Only the six linters of golangci-fix.yml fix anything. A finding none of them can fix is the sensor's to report,
so it is no error here.
"""

import os
import subprocess
import sys


def fixed(folders):
    here = os.path.dirname(os.path.abspath(__file__))
    return subprocess.run(["golangci-lint", "run", "--fix", "--issues-exit-code", "0", "--allow-parallel-runners",
                           "-c", os.path.join(here, "golangci-fix.yml"), *folders]).returncode


def main(files):
    folders = sorted({"./" + (os.path.dirname(name) or ".") for name in files})
    if not folders:
        return 0
    code = fixed(folders)
    if code and len(folders) > 1:
        # One folder that does not load (its only files are behind a build tag) stops the whole run: each alone,
        # so the others are still fixed.
        code = max(fixed([folder]) for folder in folders)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
