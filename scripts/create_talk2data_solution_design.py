from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

OUT = "docs/Talk2Data_Solution_Design_POC.docx"
BLUE = "2E74B5"
DARK = "1F4D78"
INK = "1F2937"
LIGHT = "F2F4F7"
GRAY = "5B6573"


def set_run_font(run, size=None, bold=None, color=None):
    run.font.name = "Calibri"
    run._element.rPr.rFonts.set(qn("w:ascii"), "Calibri")
    run._element.rPr.rFonts.set(qn("w:hAnsi"), "Calibri")
    if size:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def shade(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def set_cell_margins(cell, top=80, start=120, bottom=80, end=120):
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for m, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{m}"))
        if node is None:
            node = OxmlElement(f"w:{m}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_table_geometry(table, widths):
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    tbl = table._tbl
    tbl_pr = tbl.tblPr
    tbl_w = tbl_pr.first_child_found_in("w:tblW")
    tbl_w.set(qn("w:w"), "9360")
    tbl_w.set(qn("w:type"), "dxa")
    tbl_ind = OxmlElement("w:tblInd")
    tbl_ind.set(qn("w:w"), "120")
    tbl_ind.set(qn("w:type"), "dxa")
    tbl_pr.append(tbl_ind)
    grid = tbl.tblGrid
    for col, width in zip(grid.gridCol_lst, widths):
        col.set(qn("w:w"), str(width))
    for row in table.rows:
        for cell, width in zip(row.cells, widths):
            tc_w = cell._tc.tcPr.tcW
            tc_w.set(qn("w:w"), str(width))
            tc_w.set(qn("w:type"), "dxa")
            set_cell_margins(cell)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def add_para(doc, text="", bold_prefix=None, color=INK, after=6, size=11):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.line_spacing = 1.10
    if bold_prefix and text.startswith(bold_prefix):
        r = p.add_run(bold_prefix)
        set_run_font(r, size=size, bold=True, color=color)
        r = p.add_run(text[len(bold_prefix):])
        set_run_font(r, size=size, color=color)
    else:
        r = p.add_run(text)
        set_run_font(r, size=size, color=color)
    return p


def add_bullet(doc, text):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.line_spacing = 1.10
    p.paragraph_format.left_indent = Inches(0.50)
    p.paragraph_format.first_line_indent = Inches(-0.25)
    r = p.add_run(text)
    set_run_font(r, size=10.5, color=INK)


def add_heading(doc, text, level=1):
    p = doc.add_paragraph(style=f"Heading {level}")
    p.paragraph_format.space_before = Pt(16 if level == 1 else 10)
    p.paragraph_format.space_after = Pt(7 if level == 1 else 5)
    r = p.add_run(text)
    set_run_font(r, size=16 if level == 1 else 13, bold=True, color=BLUE if level < 3 else DARK)
    return p


def add_table(doc, headers, rows, widths):
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    set_table_geometry(table, widths)
    for cell, value in zip(table.rows[0].cells, headers):
        shade(cell, LIGHT)
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(value)
        set_run_font(r, size=9.5, bold=True, color=DARK)
    for row_values in rows:
        cells = table.add_row().cells
        for cell, value in zip(cells, row_values):
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.05
            r = p.add_run(value)
            set_run_font(r, size=9.2, color=INK)
    doc.add_paragraph().paragraph_format.space_after = Pt(1)


doc = Document()
sec = doc.sections[0]
sec.top_margin = sec.bottom_margin = sec.left_margin = sec.right_margin = Inches(1)
sec.header_distance = Inches(0.492)
sec.footer_distance = Inches(0.492)

styles = doc.styles
styles["Normal"].font.name = "Calibri"
styles["Normal"]._element.rPr.rFonts.set(qn("w:ascii"), "Calibri")
styles["Normal"]._element.rPr.rFonts.set(qn("w:hAnsi"), "Calibri")
styles["Normal"].font.size = Pt(11)

header = sec.header.paragraphs[0]
header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
r = header.add_run("Talk2Data | POC Solution Design")
set_run_font(r, size=8.5, color=GRAY)
footer = sec.footer.paragraphs[0]
footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = footer.add_run("Draft for EA and Security Review | 16 July 2026")
set_run_font(r, size=8.5, color=GRAY)

p = doc.add_paragraph()
p.paragraph_format.space_before = Pt(14)
p.paragraph_format.space_after = Pt(4)
r = p.add_run("SOLUTION DESIGN")
set_run_font(r, size=10, bold=True, color=BLUE)
p = doc.add_paragraph()
p.paragraph_format.space_after = Pt(4)
r = p.add_run("Talk2Data – Proof of Concept")
set_run_font(r, size=24, bold=True, color="0B2545")
p = doc.add_paragraph()
p.paragraph_format.space_after = Pt(18)
r = p.add_run("Brief architecture, software inventory and deployment rationale")
set_run_font(r, size=12, color=GRAY)

add_heading(doc, "1. Purpose and scope")
add_para(doc, "Talk2Data is a limited POC that provides a browser-based natural-language interface for governed data questions. It uses OCI Generative AI for model inference and Oracle Autonomous Database (ADB) for application and NL2SQL data access. The POC is deployed as four containerized application services on one OCI Compute VM to accelerate evaluation and simplify operations.")
add_para(doc, "This document describes the current POC design. It is not a production target architecture. The production deployment target is Oracle Kubernetes Engine (OKE), with OCI-managed networking, secrets, observability and policy controls.", bold_prefix="This document describes")

add_heading(doc, "2. POC architecture")
add_para(doc, "User browser → Web UI → API / orchestration service → OCI Generative AI and ADB. Two internal tool services support NL2SQL and controlled utility functions. All service-to-service calls remain inside the VM’s container network.")
add_table(doc, ["Layer", "POC component", "Purpose"], [
    ("Presentation", "Next.js web UI", "Browser UI and API proxy."),
    ("Application", "FastAPI / Python", "Chat API, orchestration, policy and persistence integration."),
    ("Tool services", "NL2SQL MCP; Agentic MCP", "SQL-related tools and optional utility tools."),
    ("Oracle services", "OCI GenAI; ADB; optional Object Storage", "Model inference, governed data access, and optional export storage."),
    ("Hosting", "OCI Compute VM + Podman", "POC host and container runtime."),
], [1700, 2850, 4810])

add_heading(doc, "3. Virtualization and container rationale")
add_para(doc, "The POC does not require nested virtualization. OCI Compute provides a standard virtual machine. Podman containers run inside its Linux operating system and share the VM kernel; containers are process isolation, not a second hardware virtual machine layer.")
add_bullet(doc, "Why use an OCI VM for the POC: one low-complexity deployment unit, fast rebuild/rollback, isolation from the host OS, and a consistent application package for demonstration and testing.")
add_bullet(doc, "Docker is not mandatory: the current VM guide uses Podman and podman-compose, which are Docker-compatible container tools. The application itself is not dependent on the Docker daemon.")
add_bullet(doc, "Production direction: deploy the same container images to OKE. OKE supplies orchestration, service scaling, health management, secrets integration and controlled rollout capabilities. OKE worker nodes may be OCI VMs, but this remains normal container hosting—not nested virtualization.")

add_heading(doc, "4. Software and service inventory")
add_para(doc, "The list below covers the POC architecture and its direct application dependencies. Where the POC manifest does not lock an exact release, the table records the version currently installed in the project environment as of 16 July 2026. Those versions should be locked in the release build and captured in an implementation-specific Software Bill of Materials (SBOM) before production approval; the SBOM is the authoritative record for exact transitive package versions and licenses.")
add_table(doc, ["Component / service", "Classification", "Version / constraint", "Purpose", "License / commercial status"], [
    ("OCI Compute VM, Networking", "Oracle Cloud service", "OCI service", "POC hosting and network boundary.", "Commercial OCI service; governed by the customer’s Oracle agreement."),
    ("OCI Generative AI", "Oracle Cloud service", "OCI service", "Managed model inference for chat and orchestration.", "Commercial OCI service; model availability and use governed by OCI terms."),
    ("Oracle Autonomous Database", "Oracle Cloud service", "OCI service", "Application persistence and governed NL2SQL data access.", "Commercial OCI managed database service."),
    ("Oracle Kubernetes Engine (production)", "Oracle Cloud service", "OCI service", "Production container orchestration, scaling and rollout.", "Commercial OCI managed Kubernetes service."),
    ("Oracle Object Storage (optional export)", "Oracle Cloud service", "OCI service", "Stores optional NL2SQL CSV exports.", "Commercial OCI service; used only when export is enabled."),
    ("Oracle APEX", "Oracle technology", "Not used", "Not part of this POC; possible alternative UI in a redesigned solution.", "Not a component of the current Talk2Data POC."),
    ("Oracle Linux", "Open-source operating system", "9", "VM operating system.", "Oracle Linux distribution; underlying packages have their respective open-source licenses."),
    ("Podman; podman-compose", "Open-source container tooling", "VM image/repository controlled", "Builds and runs the POC service containers.", "Apache-2.0 (Podman); GPL-2.0 (podman-compose). Docker is not required."),
    ("Python / CPython", "Open-source runtime", ">=3.11, <4.0", "Runtime for the API and MCP tool services.", "PSF License 2.0."),
    ("FastAPI; Uvicorn", "Open-source API runtime", "0.111.0; 0.30.1", "Defines and serves the HTTP API.", "MIT; BSD-3-Clause respectively."),
    ("Next.js; React; React DOM", "Open-source web runtime", "16.1.4; 19.2.3; 19.2.3", "Renders the browser UI and API proxy.", "MIT."),
    ("Other direct web packages", "Open-source web dependencies", "AI SDK 6.0.49; Mermaid 11.12.2; React Markdown 10.1.0; Vega Embed 5.1.3", "Chat presentation, diagrams, Markdown and charts.", "Package licenses apply; captured in the npm lockfile and release SBOM."),
    ("LangChain; LangGraph; langchain-oci", "Open-source orchestration", "1.2.7; 1.0.7; 0.2.2", "Agent workflow, model abstraction and OCI integration.", "MIT-licensed projects; verify exact versions in SBOM."),
    ("MCP; FastMCP", "Open-source tool protocol/runtime", "1.25.0; 2.14.5", "Exposes and connects internal/external tools.", "MIT-licensed projects; verify exact versions in SBOM."),
    ("OCI Python SDK; oci-openai; python-oracledb", "Open-source Oracle client libraries", "2.129.3; 1.0.0; 2.2.1", "Authenticates to OCI, calls OCI OpenAI-compatible APIs and connects to Oracle Database.", "Universal Permissive License 1.0 (OCI SDK, python-oracledb); oci-openai license to be confirmed in SBOM."),
    ("SQLAlchemy", "Open-source data-access library", "^2.0.0", "Application persistence: conversations and messages/attachments; MCP server and tool settings; application settings; model configuration; dashboards; Agents Center; and SQL-export job records. It maps these application entities to Oracle Autonomous Database.", "MIT License."),
    ("Pydantic Settings", "Open-source configuration library", "^2.0.0", "Loads and validates environment configuration: OCI profile, compartment and region; backend/CORS URLs; database DSN, credentials and wallet path; and optional SQL-export settings.", "MIT License."),
    ("pypdf", "Open-source PDF processing library", "^4.0.0", "PDF attachment feature in chat. For a large uploaded PDF that cannot be sent as an OCI data URL, it extracts page text so the content can be passed to OCI Generative AI; small PDFs are sent as files/data URLs instead.", "BSD-3-Clause License."),
    ("pandas; NumPy; requests; Beautiful Soup", "Open-source direct dependencies", "^2.0.0; ^1.24.0; ^2.31.0; ^4.12.0", "Data processing and optional HTTP/HTML content handling.", "Primarily permissive licenses; exact resolved versions/licenses to be captured in the release SBOM."),
    ("httpx; python-dotenv", "Open-source direct dependencies", "0.27.0; 1.2.1", "Async HTTP calls and environment configuration.", "Permissive licenses; exact resolved versions/licenses to be captured in the release SBOM."),
    ("Python and Node base images; Debian build packages", "Open-source build/runtime components", "python:3.11-slim; node:20-alpine", "Base operating environment used to build service images.", "Their component licenses apply; image digests and SBOM must be pinned for release."),
], [1600, 1300, 1900, 2200, 2210])

add_heading(doc, "5. Can the solution avoid open-source software?")
add_para(doc, "Not without a separate redesign. The current POC is an OCI-hosted custom web application and intentionally uses open-source application runtimes, frameworks and container tooling alongside Oracle managed services. OCI services do not remove the open-source software used within a custom application stack.")
add_para(doc, "A predominantly Oracle technology implementation could be assessed for production—for example, Oracle APEX for the user interface, ADB for data and PL/SQL/ORDS-based service logic, plus OCI Generative AI. That would be a new solution architecture with functional, UX, integration, testing and support implications; it is not a deployment switch for the existing POC.")

add_heading(doc, "6. Security and EA review focus")
add_bullet(doc, "Approve the POC’s OCI tenancy, compartment, IAM policy, network path and outbound allowlist; grant only the OCI GenAI, ADB and optional Object Storage access required.")
add_bullet(doc, "Store credentials and ADB wallets in OCI Vault / managed secrets; do not place them in images or source control. Use least-privilege database accounts and read-only NL2SQL controls.")
add_bullet(doc, "Pin container image digests, scan images, maintain an SBOM and patch schedule, and restrict or disable external URL-fetching / third-party MCP features unless specifically approved.")
add_bullet(doc, "For production, review OKE network policies, private endpoints, ingress/WAF, audit logging, vulnerability management, backup/DR and operational ownership.")

add_heading(doc, "7. Decision summary")
add_para(doc, "The VM-based deployment is a deliberately small POC implementation, not a production architecture and not nested virtualization. Oracle services—OCI GenAI, ADB and OCI infrastructure—are central to the design, while the current custom application layer uses open-source software. Production should move to OKE after EA and Security approval, with a release-specific SBOM and agreed security controls.", bold_prefix="The VM-based deployment")

doc.core_properties.title = "Talk2Data – POC Solution Design"
doc.core_properties.subject = "Brief architecture, inventory and virtualization rationale"
doc.core_properties.author = "Talk2Data"
doc.save(OUT)
print(OUT)
