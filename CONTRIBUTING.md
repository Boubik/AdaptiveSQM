# Contributing

Use small, focused pull requests with a clear rationale and offline regression tests. Run `python3 -m unittest discover -s tests -v` before submitting. Include sanitized synthetic IPFW/route output for parser changes. Describe appliance version and exact observed behaviour for native integration reports. Never run test automation against live production IPFW. Avoid changes that silently rewrite unrelated shaper configuration or disable ownership checks.
