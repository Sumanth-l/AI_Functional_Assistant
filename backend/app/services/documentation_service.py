"""Create a traceable, commit-scoped PDF from stored repository analysis."""
from datetime import datetime, timezone
from io import BytesIO
import re
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Flowable, Frame, PageBreak, PageTemplate,
    Paragraph, Spacer, Table, TableStyle, LongTable, KeepTogether)
from reportlab.platypus.tableofcontents import TableOfContents


INK = colors.HexColor("#19263b")
MUTED = colors.HexColor("#657287")
ACCENT = colors.HexColor("#5d55bd")
LINE = colors.HexColor("#dfe4eb")
PALE = colors.HexColor("#f5f6fa")


def _register_fonts():
    """Use ReportLab's bundled Vera fonts for common Unicode source text."""
    if "ProjectVera" in pdfmetrics.getRegisteredFontNames():
        return
    try:
        from reportlab import rl_config
        import os
        font_dir = os.path.join(os.path.dirname(rl_config.__file__), "fonts")
        pdfmetrics.registerFont(TTFont("ProjectVera", os.path.join(font_dir, "Vera.ttf")))
        pdfmetrics.registerFont(TTFont("ProjectVera-Bold", os.path.join(font_dir, "VeraBd.ttf")))
        pdfmetrics.registerFont(TTFont("ProjectVera-Italic", os.path.join(font_dir, "VeraIt.ttf")))
        pdfmetrics.registerFontFamily("ProjectVera", normal="ProjectVera", bold="ProjectVera-Bold",
                                      italic="ProjectVera-Italic", boldItalic="ProjectVera-Bold")
    except (ImportError, OSError):
        # Core PDF fonts remain a usable fallback if a packaged font is unavailable.
        return


def _text(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        if isinstance(value, dict):
            return "; ".join(f"{_text(key)}: {_text(item)}" for key, item in value.items() if item not in (None, "", [], {}))
        return "; ".join(_text(item) for item in value if item not in (None, "", [], {}))
    return str(value).strip()


def _evidence_text(items, limit=5):
    result = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        path = item.get("file_path") or item.get("path")
        start, end = item.get("line_start"), item.get("line_end")
        if path:
            line = f":{start}" if start else ""
            if start and end and end != start:
                line += f"-{end}"
            result.append(f"{path}{line}")
        elif item.get("description"):
            result.append(_text(item["description"]))
        if len(result) >= limit:
            break
    return list(dict.fromkeys(result))


def _styles():
    _register_fonts()
    base = getSampleStyleSheet()
    font = "ProjectVera" if "ProjectVera" in pdfmetrics.getRegisteredFontNames() else "Helvetica"
    bold = "ProjectVera-Bold" if font == "ProjectVera" else "Helvetica-Bold"
    italic = "ProjectVera-Italic" if font == "ProjectVera" else "Helvetica-Oblique"
    return {
        "body": ParagraphStyle("ProjectBody", parent=base["BodyText"], fontName=font, fontSize=8.6,
            leading=12.5, textColor=INK, spaceAfter=5, allowWidows=0, allowOrphans=0),
        "small": ParagraphStyle("ProjectSmall", parent=base["BodyText"], fontName=font, fontSize=7.4,
            leading=10.2, textColor=MUTED, spaceAfter=3),
        "bullet": ParagraphStyle("ProjectBullet", parent=base["BodyText"], fontName=font, fontSize=8.4,
            leading=12, leftIndent=12, firstLineIndent=-8, bulletIndent=1, textColor=INK, spaceAfter=4),
        "h1": ParagraphStyle("ProjectH1", parent=base["Heading1"], fontName=bold, fontSize=16,
            leading=20, textColor=INK, spaceBefore=8, spaceAfter=10, keepWithNext=True),
        "h2": ParagraphStyle("ProjectH2", parent=base["Heading2"], fontName=bold, fontSize=10.5,
            leading=14, textColor=ACCENT, spaceBefore=8, spaceAfter=5, keepWithNext=True),
        "cover_title": ParagraphStyle("ProjectCoverTitle", parent=base["Title"], fontName=bold, fontSize=28,
            leading=34, alignment=TA_LEFT, textColor=INK, spaceAfter=12),
        "cover_sub": ParagraphStyle("ProjectCoverSub", parent=base["BodyText"], fontName=font, fontSize=12,
            leading=18, textColor=MUTED),
        "toc_heading": ParagraphStyle("ProjectTOCHeading", parent=base["Heading1"], fontName=bold,
            fontSize=16, leading=20, textColor=INK, spaceBefore=8, spaceAfter=10),
        "toc": ParagraphStyle("ProjectTOC", parent=base["Normal"], fontName=font, fontSize=9,
            leading=14, leftIndent=8, textColor=INK),
        "table": ParagraphStyle("ProjectTable", parent=base["BodyText"], fontName=font, fontSize=7.2,
            leading=9.5, textColor=INK),
        "table_head": ParagraphStyle("ProjectTableHead", parent=base["BodyText"], fontName=bold, fontSize=7.2,
            leading=9, textColor=colors.white),
        "caption": ParagraphStyle("ProjectCaption", parent=base["BodyText"], fontName=italic, fontSize=7.1,
            leading=9.5, textColor=MUTED, spaceBefore=4, spaceAfter=8),
        "center": ParagraphStyle("ProjectCenter", parent=base["BodyText"], fontName=font, fontSize=9,
            leading=13, alignment=TA_CENTER, textColor=MUTED),
    }


class _DocumentationTemplate(BaseDocTemplate):
    def __init__(self, output, *, title, styles, **kwargs):
        super().__init__(output, pagesize=A4, title=title, author="AI Functional Assistant",
                         leftMargin=19 * mm, rightMargin=19 * mm, topMargin=21 * mm,
                         bottomMargin=19 * mm, **kwargs)
        self._styles = styles
        frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="body",
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        self.addPageTemplates([PageTemplate(id="main", frames=frame, onPage=self._draw_page_chrome)])

    def _draw_page_chrome(self, canvas, doc):
        if doc.page == 1:
            return
        canvas.saveState()
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(.5)
        canvas.line(self.leftMargin, A4[1] - 14 * mm, A4[0] - self.rightMargin, A4[1] - 14 * mm)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(self.leftMargin, A4[1] - 11 * mm, self.title[:100])
        canvas.line(self.leftMargin, 13 * mm, A4[0] - self.rightMargin, 13 * mm)
        canvas.drawString(self.leftMargin, 8.5 * mm, "AI Functional Assistant - Evidence-based project documentation")
        canvas.drawRightString(A4[0] - self.rightMargin, 8.5 * mm, f"Page {doc.page}")
        canvas.restoreState()

    def afterFlowable(self, flowable):
        if not isinstance(flowable, Paragraph):
            return
        style_name = flowable.style.name
        if style_name not in {"ProjectH1", "ProjectH2"}:
            return
        level = 0 if style_name == "ProjectH1" else 1
        label = flowable.getPlainText()
        key = f"section-{self.page}-{len(label)}-{abs(hash(label))}"
        self.canv.bookmarkPage(key)
        if level == 0:
            self.canv.addOutlineEntry(label, key, 0, False)
        self.notify("TOCEntry", (level, label, self.page, key))


class _RelationshipDiagram(Flowable):
    """Small vector diagram for verified, explicitly recorded graph edges."""
    def __init__(self, edges, *, width=470, max_edges=12):
        super().__init__()
        self.edges = edges[:max_edges]
        self.max_edges = max_edges
        self.width = width
        self.height = max(32, len(self.edges) * 31)

    @staticmethod
    def _short(value, limit=30):
        value = _text(value)
        return value if len(value) <= limit else value[:limit - 3] + "..."

    def draw(self):
        canvas = self.canv
        left_width, middle_width, right_width = 142, 135, 142
        left_x, middle_x, right_x = 0, 166, 328
        for index, edge in enumerate(self.edges):
            y = self.height - (index + 1) * 31 + 4
            for x, width, label, fill in (
                (left_x, left_width, edge["source"], colors.HexColor("#f0f1fa")),
                (middle_x, middle_width, edge["relationship"], colors.HexColor("#f6f7fa")),
                (right_x, right_width, edge["target"], colors.HexColor("#edf5f1")),
            ):
                canvas.setFillColor(fill)
                canvas.setStrokeColor(LINE)
                canvas.roundRect(x, y, width, 22, 4, fill=1, stroke=1)
                canvas.setFillColor(INK)
                canvas.setFont("Helvetica", 6.7)
                canvas.drawCentredString(x + width / 2, y + 8, self._short(label, 32))
            canvas.setStrokeColor(ACCENT)
            canvas.setLineWidth(.8)
            canvas.line(left_x + left_width + 2, y + 11, middle_x - 3, y + 11)
            canvas.line(middle_x + middle_width + 2, y + 11, right_x - 3, y + 11)
            for x in (middle_x - 3, right_x - 3):
                canvas.line(x - 4, y + 14, x, y + 11)
                canvas.line(x - 4, y + 8, x, y + 11)


def _para(value, style, *, raw=False):
    value = str(value or "")
    return Paragraph(value if raw else escape(value).replace("\n", "<br/>"), style)


def _add_section(story, title, styles):
    story.append(Paragraph(escape(title), styles["h1"]))


def _table(story, headers, rows, widths, styles):
    if not rows:
        return False
    data = [[_para(item, styles["table_head"]) for item in headers]]
    for row in rows:
        data.append([_para(_text(value) or "-", styles["table"]) for value in row])
    table = LongTable(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), .35, LINE), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, PALE]),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(table)
    story.append(Spacer(1, 6))
    return True


def _bullet(story, text, styles, evidence=None):
    if not _text(text):
        return
    item = f"• {escape(_text(text))}"
    if evidence:
        item += f" <font color='#657287'>({escape(', '.join(evidence))})</font>"
    story.append(_para(item, styles["bullet"], raw=True))


def _category_entities(entities, fragments):
    return [item for item in entities if any(fragment in (item.entity_type or "").casefold() for fragment in fragments)]


def _unique(values):
    result, seen = [], set()
    for value in values:
        value = _text(value)
        if value and value.casefold() not in seen:
            seen.add(value.casefold())
            result.append(value)
    return result


def generate_project_documentation(*, repository, technical_analysis, functional_analysis,
                                   modules=(), entities=(), features=(), rules=(), roles=(),
                                   workflows=(), module_relationships=(), dependency_graph=None,
                                   generated_at=None):
    """Return PDF bytes and a filename, using only stored analysis evidence."""
    if not technical_analysis or not functional_analysis:
        raise ValueError("Completed technical and functional analysis is required to generate documentation.")
    commit_sha = technical_analysis.commit_sha
    if functional_analysis.commit_sha != commit_sha:
        raise ValueError("Analysis records must refer to the same repository commit.")

    generated_at = generated_at or datetime.now(timezone.utc)
    repo_name = f"{repository.github_owner}/{repository.repository_name}"
    title = f"{repository.repository_name} - Project Documentation"
    styles = _styles()
    output = BytesIO()
    doc = _DocumentationTemplate(output, title=title, styles=styles)
    story = []

    # Cover
    story.extend([Spacer(1, 35 * mm), _para("PROJECT DOCUMENTATION", styles["small"]), Spacer(1, 8 * mm),
        _para(escape(repository.repository_name), styles["cover_title"]),
        _para(escape(repo_name), styles["cover_sub"]), Spacer(1, 8 * mm)])
    purpose = functional_analysis.application_purpose or ""
    if purpose:
        story.append(_para(escape(purpose), styles["body"]))
    cover_rows = [
        ["Branch", repository.selected_branch or technical_analysis.branch_name or "Unknown"],
        ["Commit", commit_sha],
        ["Generated", generated_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")],
        ["Document version", f"1.0 - analysis {technical_analysis.id} / functional v{functional_analysis.version}"],
    ]
    story.extend([Spacer(1, 12 * mm), _table(story, ["Repository snapshot", "Value"], cover_rows,
        [42 * mm, 120 * mm], styles) and Spacer(1, 1), PageBreak()])

    story.append(Paragraph("Contents", styles["toc_heading"]))
    toc = TableOfContents()
    toc.levelStyles = [styles["toc"], ParagraphStyle("ProjectTOCSub", parent=styles["toc"], leftIndent=20, fontSize=8)]
    story.extend([toc, PageBreak()])

    overview_json = functional_analysis.overview_json or {}
    coverage = []
    technologies = technical_analysis.technologies or []
    if purpose or functional_analysis.business_domain:
        _add_section(story, "Project overview and purpose", styles)
        if purpose:
            story.append(_para(purpose, styles["body"]))
        if functional_analysis.business_domain:
            story.append(_para(f"Business domain: {escape(functional_analysis.business_domain)}", styles["body"], raw=True))
        if functional_analysis.feature_count and features:
            story.append(Paragraph("Identified capabilities", styles["h2"]))
            for feature in features:
                _bullet(story, f"{feature.name}: {feature.description}", styles, _evidence_text(feature.evidence, 2))
    else:
        coverage.append("No explicit application purpose was stored in the completed functional analysis.")

    if technologies or modules:
        _add_section(story, "Technology stack and architecture", styles)
        tech_rows = []
        for item in technologies:
            if isinstance(item, dict):
                name = item.get("name") or item.get("technology")
                category = item.get("category") or item.get("type") or "Technology"
                evidence = _evidence_text(item.get("evidence"), 2)
            else:
                name, category, evidence = _text(item), "Technology", []
            if name:
                tech_rows.append((category, name, ", ".join(evidence)))
        _table(story, ["Category", "Detected technology", "Evidence"], tech_rows,
               [33 * mm, 58 * mm, 71 * mm], styles)
        if modules:
            story.append(Paragraph("Analyzed modules", styles["h2"]))
            module_rows = []
            for module in modules:
                components = [entity.name for entity in entities if entity.module_id == module.id]
                responsibility = ", ".join(_unique(components)[:12])
                module_rows.append((module.name, responsibility or "No code entities assigned",
                                    ", ".join((module.evidence_files or [])[:6])))
            _table(story, ["Module", "Source-identified components", "Evidence files"], module_rows,
                [38 * mm, 65 * mm, 59 * mm], styles)

    auth_finding = overview_json.get("authentication_finding") or (functional_analysis.role_summary or {}).get("authentication_finding")
    role_finding = overview_json.get("authorization_finding") or (functional_analysis.role_summary or {}).get("role_finding")
    if roles or auth_finding or role_finding:
        _add_section(story, "User roles, permissions and authentication", styles)
        for label, finding in (("Authentication", auth_finding), ("Authorization", role_finding)):
            if finding:
                story.append(_para(f"<b>{label}:</b> {escape(_text(finding))}", styles["body"], raw=True))
        _table(story, ["Role", "Description", "Permissions", "Evidence status", "Source"],
            [(role.role_name, role.description, _text(role.permissions), role.evidence_status,
              ", ".join(_evidence_text(role.evidence, 3))) for role in roles],
            [25 * mm, 48 * mm, 38 * mm, 25 * mm, 35 * mm], styles)
    elif not auth_finding:
        coverage.append("Authentication and authorization details were not present in the stored analysis records.")

    if workflows:
        _add_section(story, "Functional workflows and business processes", styles)
        for workflow in workflows:
            steps = sorted(workflow.steps or [], key=lambda item: item.step_order)
            story.append(Paragraph(escape(workflow.name), styles["h2"]))
            story.append(_para(workflow.description, styles["body"]))
            if workflow.trigger:
                story.append(_para(f"Trigger: {escape(workflow.trigger)}", styles["body"], raw=True))
            if workflow.evidence_status and workflow.evidence_status != "confirmed":
                story.append(_para(f"Evidence status: {escape(workflow.evidence_status)}", styles["small"], raw=True))
            _table(story, ["#", "User action", "System action", "API", "Evidence"],
                [(step.step_order, step.actor_action, step.system_action, step.api_endpoint or "",
                  ", ".join(_evidence_text(step.evidence, 2))) for step in steps],
                [10 * mm, 36 * mm, 61 * mm, 31 * mm, 33 * mm], styles)
            if len(steps) > 1:
                story.append(_RelationshipDiagram([
                    {"source": f"{step.step_order}. {step.actor_action}", "relationship": "next step", "target": f"{next_step.step_order}. {next_step.actor_action}"}
                    for step, next_step in zip(steps, steps[1:])
                ], width=doc.width, max_edges=8))
                story.append(_para("Workflow sequence from stored step order; each step is supported only to the extent indicated by its evidence status and source references.", styles["caption"]))
    elif functional_analysis.workflow_count:
        coverage.append("The analysis records report workflows, but detailed workflow records are unavailable.")
    else:
        coverage.append("No complete functional workflows were stored for this commit.")

    components = _category_entities(entities, ("react_component", "component", "screen", "page"))
    if components:
        _add_section(story, "Frontend screens, components and interactions", styles)
        _table(story, ["Component or screen", "File and lines", "Recorded details"],
            [(entity.name, f"{entity.file_path}:{entity.line_start}-{entity.line_end}", _text(entity.metadata_json))
             for entity in components], [42 * mm, 53 * mm, 75 * mm], styles)
    else:
        coverage.append("Frontend screens and components were not separately identified in code entity records.")

    backend_entities = _category_entities(entities, ("api_route", "route", "controller", "service", "middleware"))
    if backend_entities:
        _add_section(story, "Backend APIs, routes, controllers and services", styles)
        _table(story, ["Type", "Name", "File and lines", "Recorded details"],
            [(item.entity_type, item.name, f"{item.file_path}:{item.line_start}-{item.line_end}", _text(item.metadata_json))
             for item in backend_entities], [30 * mm, 39 * mm, 48 * mm, 53 * mm], styles)
    else:
        coverage.append("Backend route, controller, service or middleware entities were not identified in the technical analysis.")

    schema_entities = _category_entities(entities, ("database_model", "prisma_model", "database_table", "schema_model"))
    schema_fields = _category_entities(entities, ("database_field",))
    schema_relations = _category_entities(entities, ("database_relationship",))
    overview_models = overview_json.get("database_models") or []
    overview_relations = overview_json.get("database_relationships") or []
    if schema_entities or schema_fields or schema_relations or overview_models or overview_relations:
        _add_section(story, "Database structure and relationships", styles)
        model_rows = []
        for model in overview_models:
            if not isinstance(model, dict):
                continue
            fields = model.get("fields") or []
            field_text = "; ".join(_text(field) if not isinstance(field, dict) else
                f"{field.get('name', '')}: {field.get('type', '')}{' (optional)' if field.get('optional') else ''}"
                for field in fields[:30])
            relations = model.get("relationships") or []
            model_rows.append((model.get("name"), field_text, _text(relations), model.get("schema_source", ""),
                               ", ".join(_evidence_text(model.get("evidence"), 2))))
        if not model_rows:
            for model in schema_entities:
                prefix = f"{model.name}."
                fields = [field for field in schema_fields if field.name.startswith(prefix)]
                relations = [relation for relation in schema_relations if relation.name.startswith(prefix)]
                field_values = []
                for field in fields:
                    metadata = field.metadata_json or {}
                    type_text = _text(metadata.get("type")) or "unknown type"
                    if metadata.get("optional"):
                        type_text += "?"
                    elif metadata.get("is_list"):
                        type_text += "[]"
                    constraints = []
                    if metadata.get("required"):
                        constraints.append("required")
                    field_values.append(f"{field.name[len(prefix):]}: {type_text}" +
                        (f" ({', '.join(constraints)})" if constraints else ""))
                relation_values = []
                for relation in relations:
                    parts = relation.name.split("->", 1)
                    target = parts[1] if len(parts) == 2 else relation.name
                    relation_values.append(f"{target} ({(relation.metadata_json or {}).get('cardinality', 'relation')})")
                model_rows.append((model.name, "; ".join(field_values), "; ".join(relation_values),
                    (model.metadata_json or {}).get("schema_source", "source model"),
                    f"{model.file_path}:{model.line_start}-{model.line_end}"))
        _table(story, ["Model", "Fields", "Relationships", "Evidence type", "Source"], model_rows,
               [25 * mm, 52 * mm, 38 * mm, 24 * mm, 31 * mm], styles)
        if overview_relations:
            _table(story, ["Relationship", "Evidence"],
                [(f"{item.get('source_model', '?')}.{item.get('field', '')} -> {item.get('target_model', '?')} ({item.get('cardinality', 'relation')})"
                    if isinstance(item, dict) else _text(item),
                  ", ".join(_evidence_text(item.get("evidence"), 3)) if isinstance(item, dict) else "")
                 for item in overview_relations], [70 * mm, 100 * mm], styles)
        relation_edges = []
        if overview_relations:
            relation_edges = [{"source": item.get("source_model", "Unknown model"),
                "target": item.get("target_model", "Unknown model"),
                "relationship": item.get("cardinality", "relation"), "evidence": item.get("evidence") or []}
                for item in overview_relations if isinstance(item, dict)]
        elif schema_relations:
            for item in schema_relations:
                parts = item.name.split("->", 1)
                if len(parts) == 2:
                    relation_edges.append({"source": parts[0].split(".", 1)[0],
                        "target": parts[1], "relationship": (item.metadata_json or {}).get("cardinality", "relation"),
                        "evidence": [{"file_path": item.file_path, "line_start": item.line_start,
                                      "line_end": item.line_end}]})
        if relation_edges:
            story.append(Paragraph("Database relationship diagram", styles["h2"]))
            story.append(_RelationshipDiagram(relation_edges, width=doc.width, max_edges=12))
            story.append(_para("Relationships are shown only when represented by stored schema analysis evidence.", styles["caption"]))
        story.append(_para("Database details reflect the stored schema analysis. SQL migration evidence and ORM/schema declarations are not treated as interchangeable.", styles["caption"]))
    else:
        coverage.append("No database models or relationships were available in the stored analysis records.")

    integrations = overview_json.get("external_integrations") or []
    if integrations:
        _add_section(story, "External APIs and third-party integrations", styles)
        _table(story, ["Integration", "Kind", "Evidence"],
            [(item.get("name"), item.get("kind"), ", ".join(_evidence_text(item.get("evidence"), 4)))
             for item in integrations if isinstance(item, dict)], [45 * mm, 30 * mm, 95 * mm], styles)

    if rules or any(feature.validations for feature in features):
        _add_section(story, "Business rules, validations and conditions", styles)
        _table(story, ["Rule or validation", "Type/status", "Description", "Source"],
            [(rule.name, f"{rule.rule_type} - {rule.evidence_status}", rule.description,
              ", ".join(_evidence_text(rule.evidence, 3))) for rule in rules],
            [38 * mm, 33 * mm, 67 * mm, 32 * mm], styles)
        for feature in features:
            for validation in feature.validations or []:
                _bullet(story, f"{feature.name}: {_text(validation)}", styles, _evidence_text(feature.evidence, 2))

    graph_edges = []
    if dependency_graph:
        nodes = dependency_graph.get("nodes", {})
        for edge in dependency_graph.get("edges", []):
            if edge.get("verification_status") != "verified":
                continue
            source, target = nodes.get(edge.get("source")), nodes.get(edge.get("target"))
            if not source or not target:
                continue
            graph_edges.append({"source": source.get("name") or source.get("file_path") or edge["source"],
                "target": target.get("name") or target.get("file_path") or edge["target"],
                "relationship": edge.get("relationship_type") or "verified relationship",
                "evidence": edge.get("evidence") or []})
    if module_relationships or graph_edges:
        _add_section(story, "Module and component dependencies", styles)
        relation_rows = [(item.source_module.name if item.source_module else item.source_module_id,
                          item.relationship_type,
                          item.target_module.name if item.target_module else item.target_module_id,
                          ", ".join(_evidence_text(item.evidence, 3))) for item in module_relationships]
        _table(story, ["Source", "Relationship", "Target", "Evidence"], relation_rows,
               [35 * mm, 38 * mm, 35 * mm, 62 * mm], styles)
        if graph_edges:
            story.append(Paragraph("Overall architecture relationships", styles["h2"]))
            story.append(_RelationshipDiagram(graph_edges, width=doc.width, max_edges=12))
            story.append(_para(f"Verified architecture graph: up to 12 of {len(graph_edges)} stored relationships. Each edge is backed by analysis evidence; no missing connection is inferred.", styles["caption"]))
            _table(story, ["Source", "Relationship", "Target", "Evidence"],
                [(edge["source"], edge["relationship"], edge["target"],
                  ", ".join(_evidence_text(edge["evidence"], 3))) for edge in graph_edges[:12]],
                [35 * mm, 42 * mm, 35 * mm, 58 * mm], styles)
        module_edges = [{"source": item.source_module.name if item.source_module else str(item.source_module_id),
            "target": item.target_module.name if item.target_module else str(item.target_module_id),
            "relationship": item.relationship_type, "evidence": item.evidence or []}
            for item in module_relationships]
        if module_edges:
            story.append(Paragraph("Module interaction diagram", styles["h2"]))
            story.append(_RelationshipDiagram(module_edges, width=doc.width, max_edges=12))
            story.append(_para(f"Module interactions are limited to the {min(len(module_edges), 12)} displayed stored relationships.", styles["caption"]))
    else:
        coverage.append("No verified module or component dependency relationships were available for architecture or module interaction diagrams.")

    error_entities = _category_entities(entities, ("error_handler", "exception_handler", "error_boundary"))
    if error_entities:
        _add_section(story, "Error handling and failure scenarios", styles)
        for item in error_entities:
            _bullet(story, f"{item.name} ({item.entity_type}) in {item.file_path}:{item.line_start}-{item.line_end}", styles)
    else:
        coverage.append("Dedicated error-handler entities were not identified. Failure scenarios are included only where recorded in workflow steps or business rules.")

    if coverage:
        _add_section(story, "Analysis coverage and unavailable information", styles)
        story.append(_para("The following information was not available or was not explicitly verified in the selected commit's analysis records:", styles["body"]))
        for message in _unique(coverage):
            _bullet(story, message, styles)

    doc.multiBuild(story)
    pdf_bytes = output.getvalue()
    if not pdf_bytes.startswith(b"%PDF-"):
        raise RuntimeError("PDF generation did not produce a valid document.")
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", repository.repository_name).strip("-._") or "repository"
    return pdf_bytes, f"{safe_name}-project-documentation.pdf"
