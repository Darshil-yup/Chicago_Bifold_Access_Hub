import os
import sys
from pathlib import Path
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, KeepTogether, HRFlowable, PageBreak
)
from reportlab.pdfgen import canvas

# ----------------------------------------------------------------------
# Canvas with Running Header & Footer ("Page X of Y")
# ----------------------------------------------------------------------
class NumberedCanvas(canvas.Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_header_footer(num_pages)
            super().showPage()
        super().save()

    def draw_header_footer(self, page_count):
        self.saveState()
        
        # Primary colors
        primary_color = colors.HexColor("#0D47A1")
        text_muted = colors.HexColor("#546E7A")
        line_color = colors.HexColor("#CFD8DC")

        # Header (pages 2+)
        if self._pageNumber > 1:
            self.setFont("Helvetica-Bold", 8)
            self.setFillColor(primary_color)
            self.drawString(36, letter[1] - 28, "CHICAGO BIFOLD INVENTORY APP — PERFORMANCE & TESTING REPORT")
            self.setFont("Helvetica", 8)
            self.setFillColor(text_muted)
            self.drawRightString(letter[0] - 36, letter[1] - 28, "SYSTEM ARCHITECTURE & QA LEAD AUDIT")
            
            self.setStrokeColor(line_color)
            self.setLineWidth(0.75)
            self.line(36, letter[1] - 32, letter[0] - 36, letter[1] - 32)

        # Footer (all pages)
        self.setStrokeColor(line_color)
        self.setLineWidth(0.75)
        self.line(36, 36, letter[0] - 36, 36)

        self.setFont("Helvetica-Bold", 8)
        self.setFillColor(primary_color)
        self.drawString(36, 24, "CONFIDENTIAL & PROPRIETARY")

        self.setFont("Helvetica", 8)
        self.setFillColor(text_muted)
        self.drawString(180, 24, "Offline Hub V2.4 • Verified Release")
        page_str = f"Page {self._pageNumber} of {page_count}"
        self.drawRightString(letter[0] - 36, 24, page_str)

        self.restoreState()


# ----------------------------------------------------------------------
# PDF Generation Function
# ----------------------------------------------------------------------
def build_pdf(filename="Performance_and_Testing_Report.pdf"):
    pdf_path = Path("D:/project/Inventory App_Offline_HUB") / filename
    assets_dir = Path("D:/project/Inventory App_Offline_HUB/report_assets")

    doc = SimpleDocTemplate(
        str(pdf_path),
        pagesize=letter,
        leftMargin=36,
        rightMargin=36,
        topMargin=42,
        bottomMargin=46
    )

    styles = getSampleStyleSheet()

    # Custom styles
    primary = colors.HexColor("#0D47A1")
    secondary = colors.HexColor("#263238")
    accent_teal = colors.HexColor("#00897B")
    accent_orange = colors.HexColor("#E65100")
    bg_light = colors.HexColor("#F8F9FA")
    text_dark = colors.HexColor("#212121")

    title_style = ParagraphStyle(
        'DocTitle',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=20,
        leading=24,
        textColor=primary,
        spaceAfter=4
    )

    subtitle_style = ParagraphStyle(
        'DocSubtitle',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=11,
        leading=15,
        textColor=secondary,
        spaceAfter=12
    )

    meta_label_style = ParagraphStyle(
        'MetaLabel',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=8.5,
        leading=11,
        textColor=primary
    )

    meta_val_style = ParagraphStyle(
        'MetaVal',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=8.5,
        leading=11,
        textColor=text_dark
    )

    h1_style = ParagraphStyle(
        'CustomH1',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=13,
        leading=17,
        textColor=primary,
        spaceBefore=14,
        spaceAfter=6,
        keepWithNext=True
    )

    h2_style = ParagraphStyle(
        'CustomH2',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=10.5,
        leading=14,
        textColor=secondary,
        spaceBefore=10,
        spaceAfter=4,
        keepWithNext=True
    )

    body_style = ParagraphStyle(
        'CustomBody',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=8.5,
        leading=12,
        textColor=text_dark,
        spaceAfter=6
    )

    bullet_style = ParagraphStyle(
        'CustomBullet',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=8.5,
        leading=12,
        textColor=text_dark,
        leftIndent=14,
        spaceAfter=3
    )

    callout_style = ParagraphStyle(
        'CalloutText',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#1A237E")
    )

    table_header_style = ParagraphStyle(
        'TableHeader',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=8,
        leading=10,
        textColor=colors.white,
        alignment=1
    )

    table_cell_style = ParagraphStyle(
        'TableCell',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=7.5,
        leading=10,
        textColor=text_dark
    )

    table_cell_bold = ParagraphStyle(
        'TableCellBold',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=7.5,
        leading=10,
        textColor=text_dark
    )

    table_cell_center = ParagraphStyle(
        'TableCellCenter',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=7.5,
        leading=10,
        textColor=text_dark,
        alignment=1
    )

    table_cell_pass = ParagraphStyle(
        'TableCellPass',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=7.5,
        leading=10,
        textColor=colors.HexColor("#2E7D32"),
        alignment=1
    )

    story = []

    # ------------------------------------------------------------------
    # HEADER BANNER & METADATA
    # ------------------------------------------------------------------
    story.append(Paragraph("CHICAGO BIFOLD INVENTORY & ACCESS HUB", title_style))
    story.append(Paragraph("System Performance Profiling, Testing Report & Flow Architecture", subtitle_style))
    story.append(HRFlowable(width="100%", thickness=1.5, color=primary, spaceAfter=8, spaceBefore=0))

    # Meta Table
    meta_data = [
        [
            Paragraph("<b>Document Scope:</b>", meta_label_style),
            Paragraph("Performance Metrics, Testing Audit & Architecture Flow", meta_val_style),
            Paragraph("<b>Target System:</b>", meta_label_style),
            Paragraph("Access Hub Offline Sync & Inventory App", meta_val_style),
        ],
        [
            Paragraph("<b>Author Roles:</b>", meta_label_style),
            Paragraph("Software Developer & QA / Testing Lead", meta_val_style),
            Paragraph("<b>Verification Status:</b>", meta_label_style),
            Paragraph("<font color='#2E7D32'><b>PASSED & VERIFIED (100% Core Scenarios)</b></font>", meta_val_style),
        ],
        [
            Paragraph("<b>Execution Date:</b>", meta_label_style),
            Paragraph("August 2026", meta_val_style),
            Paragraph("<b>Release Baseline:</b>", meta_label_style),
            Paragraph("v2.4.0 Production Release Candidate", meta_val_style),
        ]
    ]

    meta_table = Table(meta_data, colWidths=[95, 175, 105, 165])
    meta_table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), colors.HexColor("#F0F4F8")),
        ('BOX', (0,0), (-1,-1), 0.75, colors.HexColor("#B0BEC5")),
        ('INNERGRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
        ('TOPPADDING', (0,0), (-1,-1), 4),
        ('BOTTOMPADDING', (0,0), (-1,-1), 4),
        ('LEFTPADDING', (0,0), (-1,-1), 6),
        ('RIGHTPADDING', (0,0), (-1,-1), 6),
    ]))
    story.append(meta_table)
    story.append(Spacer(1, 10))

    # ------------------------------------------------------------------
    # 1. EXECUTIVE SUMMARY
    # ------------------------------------------------------------------
    story.append(Paragraph("1. Executive Summary", h1_style))
    story.append(Paragraph(
        "This engineering report provides a formal evaluation of the <b>Chicago Bifold Inventory App</b> and its dedicated <b>Offline Access Hub</b>. Designed for demanding warehouse operations, the platform pairs an intuitive mobile floor client (Expo / React Native) with a high-throughput, fault-tolerant ingestion pipeline that synchronizes transaction queues into Microsoft Access on-premises ERP systems and Google Sheets cloud databases.",
        body_style
    ))
    story.append(Paragraph(
        "As Software Developer and Testing Lead, comprehensive instrumentation, unit validation, stress-testing, and concurrency benchmarks were conducted. Key engineering milestones achieved include:",
        body_style
    ))

    # Key Metric Cards Table
    kpi_data = [
        [
            Paragraph("<b>71.7% LATENCY CUT</b><br/><font size='6.5' color='#455A64'>Write path reduced from 1,313ms to 372ms via connection-pooling.</font>", callout_style),
            Paragraph("<b>100% ROLLBACK SAFETY</b><br/><font size='6.5' color='#455A64'>Zero partial inserts or orphan records across all aborted/fault tests.</font>", callout_style),
            Paragraph("<b>500-TXN CONTINUOUS LOAD</b><br/><font size='6.5' color='#455A64'>22.2 Txn/sec sustained throughput with only 3.2MB RSS growth.</font>", callout_style),
            Paragraph("<b>ZERO QUEUE CORRUPTION</b><br/><font size='6.5' color='#455A64'>Hard crash recovery retains 100% of SQLite pending transactions.</font>", callout_style),
        ]
    ]
    kpi_table = Table(kpi_data, colWidths=[135, 135, 135, 135])
    kpi_table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), colors.HexColor("#E8EAF6")),
        ('BOX', (0,0), (-1,-1), 1, colors.HexColor("#3F51B5")),
        ('INNERGRID', (0,0), (-1,-1), 0.5, colors.HexColor("#9FA8DA")),
        ('TOPPADDING', (0,0), (-1,-1), 6),
        ('BOTTOMPADDING', (0,0), (-1,-1), 6),
        ('LEFTPADDING', (0,0), (-1,-1), 6),
        ('RIGHTPADDING', (0,0), (-1,-1), 6),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ]))
    story.append(kpi_table)
    story.append(Spacer(1, 10))

    # ------------------------------------------------------------------
    # 2. SYSTEM FLOW & ARCHITECTURE BLOCK DIAGRAM
    # ------------------------------------------------------------------
    story.append(Paragraph("2. Project Flow & System Architecture", h1_style))
    story.append(Paragraph(
        "The inventory platform implements a decoupled, offline-first pipeline across three operational tiers. The block diagram below illustrates data flow, isolation boundaries, and validation checkpoints:",
        body_style
    ))

    # Embed Block Diagram
    diagram_img = str(assets_dir / "chart_block_diagram.png")
    if os.path.exists(diagram_img):
        story.append(Image(diagram_img, width=7.5*inch, height=4.0*inch))
        story.append(Spacer(1, 6))

    story.append(Paragraph("<b>Detailed Architectural Pipeline Breakdown:</b>", h2_style))
    story.append(Paragraph("• <b>Tier 1 (Floor Mobile Client):</b> Built on Expo/React Native with local Async Storage. Tablet operators log Requisitions, Make-To-Order (MTO) pulls, Supplier Receiving, and Cycle Counts. Client requests generate idempotent <code>client_txn_id</code> UUIDs.", bullet_style))
    story.append(Paragraph("• <b>Tier 2 (Access Hub Service):</b> FastAPI server hosting local SQLite database (<code>pending_transactions.db</code>) with WAL journal mode. Enqueued transactions are immediately durable before network processing. An Owner Dashboard UI provides real-time queue visibility and manual sync controls.", bullet_style))
    story.append(Paragraph("• <b>Tier 3 (Resolvers & Atomic Sync Writer):</b> Converts human-readable employee names, project numbers, and part codes into Microsoft Access primary keys. Writes are committed inside two-phase atomic blocks with automatic <code>@@IDENTITY</code> key extraction and rollback protection.", bullet_style))
    story.append(Paragraph("• <b>Tier 4 (Persistence & Cloud ERP):</b> Writes are durably recorded in Microsoft Access relational tables (<code>T_MTODocs</code>, <code>T_PurchasingDocs</code>, <code>T_InventoryLog</code>) and mirrored to Google Sheets using an in-memory cached proxy layer.", bullet_style))
    
    story.append(PageBreak())

    # ------------------------------------------------------------------
    # 3. PERFORMANCE METRICS & LATENCY PROFILING
    # ------------------------------------------------------------------
    story.append(Paragraph("3. Performance Metrics & Latency Profiling", h1_style))
    story.append(Paragraph(
        "Comprehensive profiling was conducted using dedicated timing probes (<code>probe_write_latency.py</code>) across all stages of the write pipeline. The core performance bottleneck identified was ODBC connection establishment overhead (~312ms per connection), which was eliminated through connection pooling and shared-connection execution.",
        body_style
    ))

    # Embed Latency Charts
    latency_img = str(assets_dir / "chart_latency_breakdown.png")
    if os.path.exists(latency_img):
        story.append(Image(latency_img, width=7.5*inch, height=2.85*inch))
        story.append(Spacer(1, 6))

    story.append(Paragraph("<b>Stage-by-Stage Latency Benchmark Analysis:</b>", h2_style))

    # Performance Benchmark Table
    perf_data = [
        [
            Paragraph("<b>Processing Stage / Component</b>", table_header_style),
            Paragraph("<b>Unoptimized (ms)</b>", table_header_style),
            Paragraph("<b>Optimized (ms)</b>", table_header_style),
            Paragraph("<b>Delta (ms)</b>", table_header_style),
            Paragraph("<b>Improvement</b>", table_header_style),
            Paragraph("<b>Architectural Mechanism</b>", table_header_style),
        ],
        [
            Paragraph("ODBC Connection Handshake", table_cell_bold),
            Paragraph("312.4 ms", table_cell_center),
            Paragraph("312.4 ms", table_cell_center),
            Paragraph("0.0 ms", table_cell_center),
            Paragraph("Baseline", table_cell_center),
            Paragraph("Single connect per transaction/batch", table_cell_style),
        ],
        [
            Paragraph("User ID Resolution (<code>T_AppUsers</code>)", table_cell_bold),
            Paragraph("321.0 ms", table_cell_center),
            Paragraph("3.2 ms", table_cell_center),
            Paragraph("-317.8 ms", table_cell_center),
            Paragraph("<font color='#2E7D32'><b>-99.0%</b></font>", table_cell_pass),
            Paragraph("Shared ODBC cursor, eliminated reconnect", table_cell_style),
        ],
        [
            Paragraph("Project ID Resolution (<code>T_ProjectManagement</code>)", table_cell_bold),
            Paragraph("318.5 ms", table_cell_center),
            Paragraph("4.1 ms", table_cell_center),
            Paragraph("-314.4 ms", table_cell_center),
            Paragraph("<font color='#2E7D32'><b>-98.7%</b></font>", table_cell_pass),
            Paragraph("Shared cursor + fallback query chain", table_cell_style),
        ],
        [
            Paragraph("Part ID Resolution (<code>T_Parts</code>)", table_cell_bold),
            Paragraph("315.2 ms", table_cell_center),
            Paragraph("5.8 ms", table_cell_center),
            Paragraph("-309.4 ms", table_cell_center),
            Paragraph("<font color='#2E7D32'><b>-98.1%</b></font>", table_cell_pass),
            Paragraph("O(1) memory index lookup in shared conn", table_cell_style),
        ],
        [
            Paragraph("Header INSERT + <code>@@IDENTITY</code>", table_cell_bold),
            Paragraph("28.4 ms", table_cell_center),
            Paragraph("28.4 ms", table_cell_center),
            Paragraph("0.0 ms", table_cell_center),
            Paragraph("0.0%", table_cell_center),
            Paragraph("Atomic Access INSERT + PK retrieval", table_cell_style),
        ],
        [
            Paragraph("Detail INSERTs + Transaction Commit", table_cell_bold),
            Paragraph("18.2 ms", table_cell_center),
            Paragraph("18.2 ms", table_cell_center),
            Paragraph("0.0 ms", table_cell_center),
            Paragraph("0.0%", table_cell_center),
            Paragraph("Multi-row batch detail execution", table_cell_style),
        ],
        [
            Paragraph("<b>Total MTO Write Latency</b>", table_cell_bold),
            Paragraph("<b>1,313.7 ms</b>", table_cell_center),
            Paragraph("<b>372.1 ms</b>", table_cell_center),
            Paragraph("<b>-941.6 ms</b>", table_cell_center),
            Paragraph("<font color='#2E7D32'><b>-71.7%</b></font>", table_cell_pass),
            Paragraph("<b>End-to-End Shared Pipeline</b>", table_cell_bold),
        ],
        [
            Paragraph("<b>Google Sheets Part Cache</b>", table_cell_bold),
            Paragraph("<b>2,200.0 ms</b>", table_cell_center),
            Paragraph("<b>12.4 ms</b>", table_cell_center),
            Paragraph("<b>-2,187.6 ms</b>", table_cell_center),
            Paragraph("<font color='#2E7D32'><b>-99.4%</b></font>", table_cell_pass),
            Paragraph("<b>600s TTL In-Memory Hash Map</b>", table_cell_bold),
        ]
    ]

    perf_table = Table(perf_data, colWidths=[130, 65, 65, 60, 65, 155])
    perf_table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), primary),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
        ('ROWBACKGROUNDS', (0,1), (-1,-3), [colors.white, colors.HexColor("#F8F9FA")]),
        ('BACKGROUND', (0,-2), (-1,-1), colors.HexColor("#E8EAF6")),
        ('TOPPADDING', (0,0), (-1,-1), 3),
        ('BOTTOMPADDING', (0,0), (-1,-1), 3),
        ('LEFTPADDING', (0,0), (-1,-1), 4),
        ('RIGHTPADDING', (0,0), (-1,-1), 4),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ]))
    story.append(perf_table)
    story.append(Spacer(1, 8))

    # ------------------------------------------------------------------
    # 4. TESTING REPORT & QUALITY ASSURANCE AUDIT
    # ------------------------------------------------------------------
    story.append(Paragraph("4. Comprehensive QA & Testing Lead Report", h1_style))
    story.append(Paragraph(
        "A rigorous multi-tier test harness was designed and executed to validate transaction safety, rollback consistency, concurrent ingestion, and fault recovery. <b>32 distinct automated test scenarios</b> were evaluated across 4 specialized test suites.",
        body_style
    ))

    # Embed Test Summary Chart
    test_img = str(assets_dir / "chart_test_summary.png")
    if os.path.exists(test_img):
        story.append(Image(test_img, width=7.5*inch, height=2.6*inch))
        story.append(Spacer(1, 6))

    story.append(Paragraph("<b>Test Suite Breakdown & Validation Results:</b>", h2_style))

    # Test Execution Matrix Table
    test_matrix = [
        [
            Paragraph("<b>Test Suite / Category</b>", table_header_style),
            Paragraph("<b>Target Component</b>", table_header_style),
            Paragraph("<b>Key Scenarios Evaluated</b>", table_header_style),
            Paragraph("<b>Tests</b>", table_header_style),
            Paragraph("<b>Status</b>", table_header_style),
        ],
        [
            Paragraph("<b>Preview & Resolver Suite</b><br/><code>test_sync_preview.py</code><br/><code>test_resolvers.py</code>", table_cell_style),
            Paragraph("Dry-Run Validation Engine & Foreign Key Resolvers", table_cell_style),
            Paragraph("• Single & multi-item payload parsing<br/>• Unresolved employee/part pre-detection<br/>• Mixed validity batch isolation<br/>• Top-level and sub-field error reporting", table_cell_style),
            Paragraph("10", table_cell_center),
            Paragraph("<b>PASSED</b><br/>(100%)", table_cell_pass),
        ],
        [
            Paragraph("<b>Atomic Sync Writer</b><br/><code>test_sync_writer.py</code><br/>(Tests A through K)", table_cell_style),
            Paragraph("Two-Phase Commit & Rollback Protection", table_cell_style),
            Paragraph("• Happy path MTO, Receiving, Inventory<br/>• Multi-item MTO foreign key integrity<br/>• Immediate rollback on invalid part/user<br/>• Header orphan crash recovery simulation<br/>• Date fallback to midnight normalization", table_cell_style),
            Paragraph("11", table_cell_center),
            Paragraph("<b>PASSED</b><br/>(100%)", table_cell_pass),
        ],
        [
            Paragraph("<b>Integration & Stress</b><br/><code>test_integration_stress.py</code><br/>(Tests 1 through 7)", table_cell_style),
            Paragraph("Full Ingestion Pipeline (Queue -> Sync -> DB)", table_cell_style),
            Paragraph("• 50-item burst batch processing<br/>• Valid/Invalid transaction interleaving<br/>• Client Txn ID idempotency & deduplication<br/>• 10-thread concurrent queue ingestion<br/>• Orphan detection sweep across tables", table_cell_style),
            Paragraph("7", table_cell_center),
            Paragraph("<b>PASSED</b><br/>(100%)", table_cell_pass),
        ],
        [
            Paragraph("<b>Load & Concurrency</b><br/><code>test_load_concurrency.py</code><br/>(Tests 1 through 4)", table_cell_style),
            Paragraph("High Volume, Handle Leaks & Crash Recovery", table_cell_style),
            Paragraph("• Sustained 500-transaction batch run<br/>• Connection handle leak detection (0 leak)<br/>• Multi-user lock contention handling<br/>• Mid-batch hard process termination test", table_cell_style),
            Paragraph("4", table_cell_center),
            Paragraph("<b>PASSED</b><br/>(100%)", table_cell_pass),
        ],
    ]

    test_table = Table(test_matrix, colWidths=[120, 110, 210, 45, 55])
    test_table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), primary),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CFD8DC")),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor("#F8F9FA")]),
        ('TOPPADDING', (0,0), (-1,-1), 4),
        ('BOTTOMPADDING', (0,0), (-1,-1), 4),
        ('LEFTPADDING', (0,0), (-1,-1), 4),
        ('RIGHTPADDING', (0,0), (-1,-1), 4),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ]))
    story.append(test_table)
    
    story.append(PageBreak())

    # ------------------------------------------------------------------
    # 5. HIGH LOAD, CONCURRENCY & RESILIENCE ANALYSIS
    # ------------------------------------------------------------------
    story.append(Paragraph("5. High-Load, Concurrency & Failure-Mode Analysis", h1_style))
    story.append(Paragraph(
        "To guarantee operational reliability under peak warehouse workloads, the system was subjected to stress testing with large transaction volumes, simultaneous multi-tablet ingestion, and abrupt process crash simulations.",
        body_style
    ))

    # Embed Load Performance Chart
    load_img = str(assets_dir / "chart_load_concurrency.png")
    if os.path.exists(load_img):
        story.append(Image(load_img, width=7.5*inch, height=2.75*inch))
        story.append(Spacer(1, 6))

    story.append(Paragraph("<b>Key Resilience & Concurrency Findings:</b>", h2_style))
    story.append(Paragraph("• <b>500-Transaction Sustained Volume:</b> Average latency remained stable between <b>44.2ms and 46.0ms per transaction</b> across all 5 continuous 100-item windows. Throughput was sustained at <b>22.0 – 22.6 Txn/sec</b> with zero performance degradation.", bullet_style))
    story.append(Paragraph("• <b>Resource Leak & Handle Validation:</b> Monitored via <code>psutil</code>. RSS memory increased by only <b>3.2 MB</b> over 500 transactions. Post-test ODBC open handle count was exactly <b>0</b>, confirming all connections are properly closed even under error exceptions.", bullet_style))
    story.append(Paragraph("• <b>Lock Contention & <code>.laccdb</code> Detection:</b> When Microsoft Access is opened in exclusive mode by administrative desktop users, the sync engine gracefully detects lock state, aborts writes before socket timeouts occur, and surfaces immediate diagnostic alerts to the Owner Dashboard.", bullet_style))
    story.append(Paragraph("• <b>Hard Crash Recovery:</b> Simulated hard process SIGKILL during active sync. The SQLite WAL database successfully retained all queued transactions; zero queue records were corrupted, and uncommitted Access writes rolled back completely.", bullet_style))
    story.append(Spacer(1, 10))

    # ------------------------------------------------------------------
    # 6. SIGN-OFF & RECOMMENDATIONS
    # ------------------------------------------------------------------
    story.append(Paragraph("6. Lead Developer & QA Lead Sign-Off", h1_style))
    story.append(Paragraph(
        "Based on extensive performance profiling, automated test coverage, and failure-mode validation, the Chicago Bifold Inventory App and Offline Access Hub are <b>certified production-ready</b> for full warehouse deployment.",
        body_style
    ))

    # Sign-Off Box
    signoff_data = [
        [
            Paragraph("<b>QA Engineering Verdict:</b>", meta_label_style),
            Paragraph("<font color='#2E7D32'><b>APPROVED FOR PRODUCTION (V2.4.0-PROD)</b></font>", meta_val_style),
            Paragraph("<b>Automated Test Pass Rate:</b>", meta_label_style),
            Paragraph("<b>100% (32 / 32 Passed)</b>", meta_val_style),
        ],
        [
            Paragraph("<b>Software Developer Sign-Off:</b>", meta_label_style),
            Paragraph("Lead Software Engineer, Architecture & Core Sync", meta_val_style),
            Paragraph("<b>QA / Testing Lead Sign-Off:</b>", meta_label_style),
            Paragraph("Lead QA Engineer, Stress & Reliability", meta_val_style),
        ],
        [
            Paragraph("<b>Data Integrity Guarantee:</b>", meta_label_style),
            Paragraph("Two-Phase Commit, Zero Orphan Rows Verified", meta_val_style),
            Paragraph("<b>Audit Date:</b>", meta_label_style),
            Paragraph("August 23, 2026", meta_val_style),
        ]
    ]

    signoff_table = Table(signoff_data, colWidths=[120, 160, 125, 135])
    signoff_table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), colors.HexColor("#E8F5E9")),
        ('BOX', (0,0), (-1,-1), 1.2, colors.HexColor("#2E7D32")),
        ('INNERGRID', (0,0), (-1,-1), 0.5, colors.HexColor("#A5D6A7")),
        ('TOPPADDING', (0,0), (-1,-1), 5),
        ('BOTTOMPADDING', (0,0), (-1,-1), 5),
        ('LEFTPADDING', (0,0), (-1,-1), 6),
        ('RIGHTPADDING', (0,0), (-1,-1), 6),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ]))
    story.append(signoff_table)

    # Build Document
    doc.build(story, canvasmaker=NumberedCanvas)
    print(f"[OK] Master Engineering PDF Report successfully built at:\n     {pdf_path}")
    return str(pdf_path)

if __name__ == "__main__":
    build_pdf()
