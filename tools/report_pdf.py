"""report/REPORT.md у report/REPORT.html і report/REPORT.pdf (A4) через Chrome.

    python3 -m venv /tmp/md && /tmp/md/bin/pip install -q markdown
    /tmp/md/bin/python tools/report_pdf.py
"""
import pathlib, subprocess
import markdown

R = pathlib.Path(__file__).resolve().parent.parent / "report"
CSS = """
@page { size: A4; margin: 18mm 16mm; }
body { font-family: 'Inter', 'DejaVu Sans', Arial, sans-serif; font-size: 10.5pt; line-height: 1.45; color: #14213D; }
h1 { font-size: 20pt; margin-top: 0; } h1:not(:first-of-type) { page-break-before: always; color: #2259B8; }
h2 { font-size: 14pt; margin-top: 18pt; } h3 { font-size: 12pt; }
table { border-collapse: collapse; width: 100%; margin: 8pt 0; font-size: 9.5pt; page-break-inside: avoid; }
th, td { border: 1px solid #CBD2DC; padding: 4pt 6pt; text-align: left; vertical-align: top; } th { background: #E9EDF3; }
pre { background: #F4F5F7; padding: 6pt 8pt; font-size: 9pt; white-space: pre-wrap; page-break-inside: avoid; }
code { font-size: 9pt; } img { max-width: 100%; display: block; margin: 8pt auto 2pt; page-break-inside: avoid; }
p > em:only-child { display: block; font-size: 9pt; color: #4A5568; text-align: center; margin-bottom: 8pt; }
"""
html = markdown.markdown((R / "REPORT.md").read_text(), extensions=["tables", "fenced_code"])
(R / "REPORT.html").write_text(f"<!DOCTYPE html><html lang='uk'><head><meta charset='utf-8'><title>UZ Booking: звіт</title>"
                               f"<style>{CSS}</style></head><body>{html}</body></html>")
subprocess.run(["google-chrome", "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                f"--print-to-pdf={R / 'REPORT.pdf'}", (R / "REPORT.html").as_uri()], check=True, capture_output=True)
print(R / "REPORT.pdf")
