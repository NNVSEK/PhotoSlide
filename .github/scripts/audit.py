"""Dependency check: fail when a known vulnerability has a fixed version available (time to update);
list vulnerabilities without a fix yet as warnings."""
import json
import subprocess
import sys

out = subprocess.run([sys.executable, "-m", "pip_audit", "-r", "requirements.txt", "-f", "json",
                      "--progress-spinner", "off"], capture_output=True, text=True)
try:
    report = json.loads(out.stdout)
except json.JSONDecodeError:
    print(out.stdout, out.stderr)
    sys.exit("pip-audit did not return a report")

fixable, unfixed = [], []
for dep in report.get("dependencies", []):
    for v in dep.get("vulns", []):
        line = f"{dep['name']} {dep.get('version', '?')}: {v['id']}"
        if v.get("fix_versions"):
            fixable.append(f"{line} -> update to {', '.join(v['fix_versions'])}")
        else:
            unfixed.append(line + " (no fixed version yet)")

for line in unfixed:
    print(f"::warning title=Dependency vulnerability (no fix yet)::{line}")
for line in fixable:
    print(f"::error title=Dependency vulnerability (fix available)::{line}")
print(f"{len(fixable)} fixable, {len(unfixed)} without a fix yet.")
sys.exit(1 if fixable else 0)
