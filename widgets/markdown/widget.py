import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from PyQt6.QtCore import QPointF, QSize, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QFontMetrics, QIcon, QPainter, QPixmap, QPolygonF
from PyQt6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTextBrowser,
    QToolButton,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from desk.file_watch import SingleFileWatcher
from desk.mermaid import MermaidParseError, detect_diagram_kind, parse as parse_mermaid
from desk.persisted_path import persist_path, resolve_persisted_path
from desk.shell import current_context
from desk.shell.qt_controls.painted_branches import PaintedBranchTreeWidget
from desk.svg_view import SvgView
from desk_services.transforms import TransformError

logger = logging.getLogger(__name__)

PLACEHOLDER_TEXT = "No file open — click Open to choose a Markdown file."
MARKDOWN_FILTER = "Markdown (*.md *.markdown *.mdown *.mkd *.mdwn);;All files (*)"

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(text: str) -> str:
    """Kebab-case slug for the "Save As" default filename (TODO
    9743419) -- e.g. "# My Investigation Notes" -> "my-investigation
    -notes". Falls back to "untitled" for empty/all-punctuation input."""
    stripped = text.lstrip("#").strip()
    slug = _SLUG_RE.sub("-", stripped.lower()).strip("-")
    return slug or "untitled"

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^```\s*([A-Za-z0-9_+-]*)\s*$")


@dataclass
class _RawBlock:
    """One piece of a split document: a heading line, a raw Markdown
    chunk (fed to QTextBrowser.setMarkdown() verbatim -- covers
    everything Qt's own Markdown support already handles for free:
    bold/italic/links/lists/tables/blockquotes/images/non-Mermaid code
    fences), or an isolated ```mermaid fence's contents."""

    kind: str  # "heading" | "text" | "mermaid"
    level: int = 0
    content: str = ""


def _split_blocks(text: str) -> list[_RawBlock]:
    """Fence-aware split: a fenced code block's lines are never scanned
    for headings, and a ```mermaid fence is pulled out as its own block
    instead of staying in the surrounding text chunk."""
    blocks: list[_RawBlock] = []
    text_buf: list[str] = []
    lines = text.splitlines()
    i = 0

    def flush_text() -> None:
        if text_buf:
            joined = "\n".join(text_buf).strip("\n")
            if joined.strip():
                blocks.append(_RawBlock(kind="text", content=joined))
            text_buf.clear()

    while i < len(lines):
        line = lines[i]

        fence_match = _FENCE_RE.match(line)
        if fence_match:
            language = fence_match.group(1).lower()
            fence_lines = [line]
            body_lines: list[str] = []
            i += 1
            while i < len(lines) and lines[i].strip() != "```":
                fence_lines.append(lines[i])
                body_lines.append(lines[i])
                i += 1
            if i < len(lines):
                fence_lines.append(lines[i])  # closing fence
                i += 1
            if language == "mermaid":
                flush_text()
                blocks.append(_RawBlock(kind="mermaid", content="\n".join(body_lines)))
            else:
                text_buf.extend(fence_lines)
            continue

        heading_match = _HEADING_RE.match(line)
        if heading_match:
            flush_text()
            blocks.append(
                _RawBlock(kind="heading", level=len(heading_match.group(1)), content=heading_match.group(2).strip())
            )
            i += 1
            continue

        text_buf.append(line)
        i += 1

    flush_text()
    return blocks


@dataclass
class _Section:
    level: int
    title: str
    blocks: list[_RawBlock] = field(default_factory=list)
    children: list["_Section"] = field(default_factory=list)


def _build_sections(blocks: list[_RawBlock]) -> tuple[list[_RawBlock], list[_Section]]:
    """Folds a flat block list into a heading-nested outline: returns
    (blocks before the first heading, top-level sections)."""
    preamble: list[_RawBlock] = []
    roots: list[_Section] = []
    stack: list[_Section] = []

    for block in blocks:
        if block.kind == "heading":
            section = _Section(level=block.level, title=block.content)
            while stack and stack[-1].level >= section.level:
                stack.pop()
            (stack[-1].children if stack else roots).append(section)
            stack.append(section)
        elif stack:
            stack[-1].blocks.append(block)
        else:
            preamble.append(block)

    return preamble, roots


class _AutoHeightTextBrowser(QTextBrowser):
    """A QTextBrowser that sizes itself to its content's actual height
    instead of offering its own scrollable viewport -- so it behaves as
    an inline flowed block inside the outer QScrollArea, not a nested
    scroll area of its own."""

    def __init__(self, markdown: str, base_dir: Path, parent=None) -> None:
        super().__init__(parent)
        # TODO 99ed232: never let QTextBrowser follow a link itself -- its
        # built-in navigation replaces this block's document with the
        # target file, resolved against the process's working directory
        # (Desk's checkout), not the project. Every click goes through
        # _on_anchor_clicked instead.
        self._base_dir = base_dir
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self._on_anchor_clicked)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        # Resolves relative image references (raster and, indirectly via
        # the QtSvg image-format plugin, SVG -- see
        # qtextbrowser-images-svg-controls.md) against the source file's
        # own directory.
        self.document().setBaseUrl(QUrl.fromLocalFile(f"{base_dir}/"))
        self.setMarkdown(markdown)
        self.document().documentLayout().documentSizeChanged.connect(self._update_height)
        self._update_height()

    def _update_height(self, *_args) -> None:
        self.setFixedHeight(int(self.document().size().height()) + 4)

    def _on_anchor_clicked(self, url: QUrl) -> None:
        """TODO 99ed232: a clicked link never replaces this block's own
        text. `#fragment`: scroll within the block. A URL with a scheme
        other than `file` (http, https, mailto...): the system handler.
        Anything else is a path relative to the markdown file's own
        directory (or a `file:` URL): opened through the shared
        editor-or-scrap service, same as the widget's Edit button, if it
        exists on disk."""
        if url.scheme() == "" and url.path() == "" and url.hasFragment():
            self.scrollToAnchor(url.fragment())
            return
        if url.scheme() not in ("", "file"):
            QDesktopServices.openUrl(url)
            return
        raw = url.toLocalFile() if url.scheme() == "file" else url.path()
        target = Path(raw)
        if not target.is_absolute():
            target = self._base_dir / target
        if not target.exists():
            logger.warning("Markdown link target does not exist: %s", target)
            return
        opener = current_context.get_editor_or_scrap_opener()
        if opener is not None:
            opener(target)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.document().setTextWidth(self.viewport().width())
        self._update_height()


_MERMAID_TRANSFORM_ID_BY_KIND = {
    "flowchart": "mermaid_flowchart_svg",
    "state": "mermaid_state_svg",
}
_MERMAID_MAX_HEIGHT = 560  # matches the retired MermaidDiagramWidget's own bound


_UNKNOWN_TRANSFORM_PREFIX = "Unknown transform: "  # matches _require's own wording in desk_services.transforms.service


def _build_mermaid_widget(content: str) -> QWidget:
    """Renders a ```mermaid fence's content by calling the Desk
    Service (TODO `a9e2ba7`, see design-docs/transforms.md) for the
    diagram-type-specific transform, instead of embedding a live
    `MermaidDiagramWidget` scene directly (retired -- see
    `desk.mermaid`). Falls back to the raw source text + an
    explanatory note (matching that widget's own former fallback
    shape) for a diagram type with no transform yet, or if the
    transform itself fails -- a broken/missing transform must never
    propagate out of here (TODO `810a5d6`'s reasoning: this runs while
    building a document's block widgets, an uncaught exception there
    is fatal to the whole process in this PyQt6 setup).

    TODO 9fe03a1: distinguishes *why* rendering didn't happen, instead
    of collapsing every failure into one generic note (revisits TODO
    `a9e2ba7`'s original "collapse all of them" decision). A
    diagram-kind-unsupported case can only ever be one thing (no
    transform exists for it, full stop); the other two require a
    positive signal to tell apart, obtained differently for each:

    - A `MermaidParseError` is detected by calling `desk.mermaid.parse`
      directly, in-process, ourselves, *before* invoking the transform
      -- both Mermaid transforms are thin, synchronous, same-process
      Python wrappers around this exact function (see
      `desk_transforms/mermaid_flowchart_svg/transform.py`), but by the
      time an exception it raises has round-tripped through
      `TransformsService._invoke`'s own generic `except Exception as e:
      on_result(None, str(e))`, it has already been flattened to a
      plain string -- the type is gone, so there is nothing left to
      `except MermaidParseError` against at that point. Parsing here
      ourselves first, while the real exception object still exists,
      is what actually recovers it. The transform then parses the same
      (by-value, unmutated) content again -- a harmless, cheap
      redundant parse, not a race.
    - "no transform registered for this project" vs. "the transform
      raised for some other reason" both surface as a flat
      `TransformError`/`Exception` string by the time they reach here
      (same flattening) -- distinguished the same way this codebase's
      own tests already do (`tests/verify/verify_transforms_service.py`),
      by the literal `"Unknown transform: "` prefix `_require`
      (`desk_services.transforms.service`) always uses for exactly this
      case."""
    diagram_kind = detect_diagram_kind(content)
    transform_id = _MERMAID_TRANSFORM_ID_BY_KIND.get(diagram_kind)
    if transform_id is None:
        return _mermaid_fallback_widget(
            content, "(unsupported Mermaid diagram type -- only flowchart/graph and stateDiagram are rendered)"
        )
    try:
        parse_mermaid(content)
    except MermaidParseError as e:
        return _mermaid_fallback_widget(content, f"(Mermaid syntax error: {e})")
    runner = current_context.get_transform_runner_blocking()
    if runner is None:
        return _mermaid_fallback_widget(content, "(no Mermaid transform service available)")
    try:
        svg = runner(transform_id, content, None)
    except Exception as e:  # noqa: BLE001 -- see docstring: never propagate a transform's own bug
        logger.error("Failed to render Mermaid diagram via transform %r", transform_id, exc_info=True)
        if isinstance(e, TransformError) and str(e).startswith(_UNKNOWN_TRANSFORM_PREFIX):
            return _mermaid_fallback_widget(
                content,
                f"(no {transform_id!r} transform found in this project -- see tempui-markdown.md's "
                "\"Supported Mermaid subset\" section)",
            )
        return _mermaid_fallback_widget(content, f"(Mermaid rendering failed: {e})")
    view = SvgView()
    if view.load(svg.encode("utf-8")) and view.is_valid():
        natural = view.content_size()
        if natural.width() > 0:
            height = min(_MERMAID_MAX_HEIGHT, max(60, natural.height()))
            view.setMinimumHeight(int(height))
        return view
    logger.error("Transform %r produced invalid SVG output for a Mermaid diagram", transform_id)
    return _mermaid_fallback_widget(content, f"(the {transform_id!r} transform produced invalid SVG output)")


def _mermaid_fallback_widget(content: str, note: str) -> QWidget:
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    source_label = QLabel(content)
    source_label.setWordWrap(True)
    source_label.setFont(QFont("Menlo"))
    source_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(source_label)
    note_label = QLabel(note)
    note_label.setWordWrap(True)
    note_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
    layout.addWidget(note_label)
    return widget


def _build_block_widget(block: _RawBlock, base_dir: Path) -> QWidget:
    if block.kind == "mermaid":
        return _build_mermaid_widget(block.content)
    return _AutoHeightTextBrowser(block.content, base_dir)


def _arrow_icon(px: int, expanded: bool, color: QColor) -> QIcon:
    """A down (expanded) or right (collapsed) triangle filling most of a
    `px`-square, painted at 2x for crispness."""
    scale = 2
    pixmap = QPixmap(px * scale, px * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(color)
    painter.setPen(Qt.PenStyle.NoPen)
    c, r = px * scale / 2, px * scale * 0.28
    if expanded:
        points = [QPointF(c - r, c - r * 0.6), QPointF(c + r, c - r * 0.6), QPointF(c, c + r * 0.7)]
    else:
        points = [QPointF(c - r * 0.6, c - r), QPointF(c - r * 0.6, c + r), QPointF(c + r * 0.7, c)]
    painter.drawPolygon(QPolygonF(points))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return QIcon(pixmap)


class _SectionWidget(QWidget):
    """A foldable section: a disclosure header (heading text, sized/
    weighted by level) plus a body holding this section's own blocks
    and, recursively, its child sections."""

    def __init__(self, section: _Section, base_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self.section = section
        self.child_widgets: list["_SectionWidget"] = []
        self._parent_section_widget: "_SectionWidget | None" = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)

        self.toggle = QToolButton()
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setCheckable(True)
        self.toggle.setChecked(True)
        self.toggle.setAutoRaise(True)
        self.toggle.setText(section.title or "(untitled section)")
        font = self.toggle.font()
        font.setPointSize(max(9, 16 - section.level * 2))
        font.setBold(section.level <= 2)
        self.toggle.setFont(font)
        # The arrow is a painted icon sized from this level's font, not
        # setArrowType()'s native-style arrow, whose size ignores the
        # font and which desyncs under canvas zoom (TODO 333bebf).
        self._arrow_px = QFontMetrics(font).height()
        self.toggle.setIconSize(QSize(self._arrow_px, self._arrow_px))
        self._update_arrow(True)
        self.toggle.clicked.connect(self._on_toggle)
        outer.addWidget(self.toggle)

        self.body = QWidget()
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(18, 0, 0, 0)
        body_layout.setSpacing(6)
        for block in section.blocks:
            body_layout.addWidget(_build_block_widget(block, base_dir))
        for child in section.children:
            child_widget = _SectionWidget(child, base_dir)
            child_widget._parent_section_widget = self
            self.child_widgets.append(child_widget)
            body_layout.addWidget(child_widget)
        outer.addWidget(self.body)

    def _on_toggle(self, checked: bool) -> None:
        self.body.setVisible(checked)
        self._update_arrow(checked)

    def _update_arrow(self, expanded: bool) -> None:
        self.toggle.setIcon(_arrow_icon(self._arrow_px, expanded, self.toggle.palette().buttonText().color()))

    def set_expanded(self, expanded: bool) -> None:
        self.toggle.setChecked(expanded)
        self._on_toggle(expanded)


class MarkdownWidget(QWidget):
    """Markdown viewer with a left-hand TOC treeview, foldable
    sections, and inline Mermaid diagram rendering (see desk.mermaid),
    on top of QTextBrowser's own native image/SVG handling for
    everything else. See plans/markdown-ex-widget.md.

    Also renders tempui `Markdown <label>` content directly
    (`set_tempui_content`, TODO 9743419) -- unlike a normal file-backed
    instance, a tempui-bound one shows a "Save As" button in place of
    "Open" (there's no "open a different file" concept for it)."""

    external_path_changed = pyqtSignal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._current_path: Path | None = None
        self._last_dir = current_context.get_current_desk_directory() or Path.home()
        self._tempui_bound = False
        self._tempui_content = ""

        self._label = QLabel()
        self._label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._open_button = QPushButton("Open")
        self._open_button.clicked.connect(self._on_open_button_clicked)
        # TODO da4f9c0: disabled until a real file is loaded -- there's
        # nothing to edit yet with no file, or while tempui-bound (no
        # backing file at all, see set_tempui_content).
        self._edit_button = QPushButton("Edit")
        self._edit_button.setEnabled(False)
        self._edit_button.clicked.connect(self._edit_current_file)
        toolbar = QHBoxLayout()
        toolbar.addWidget(self._open_button)
        toolbar.addWidget(self._edit_button)
        toolbar.addStretch()
        toolbar.addWidget(self._label)

        self._toc = PaintedBranchTreeWidget()
        self._toc.setHeaderHidden(True)
        self._toc.itemClicked.connect(self._on_toc_clicked)

        self._content = QWidget()
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(8, 8, 8, 8)
        self._content_layout.setSpacing(10)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setWidget(self._content)

        splitter = QSplitter()
        splitter.addWidget(self._toc)
        splitter.addWidget(self._scroll)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([220, 680])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(toolbar)
        layout.addWidget(splitter, stretch=1)

        self._watcher = SingleFileWatcher(self)
        self._watcher.changed.connect(self._reload)
        # Capture the watcher (not self) so the teardown closure never
        # touches this widget's Qt state during destruction -- mirrors
        # the Markdown/TODO widgets' own teardown pattern.
        watcher = self._watcher
        self.destroyed.connect(lambda: watcher.stop())

        self._show_placeholder()

    def _clear_content(self) -> None:
        while self._content_layout.count():
            item = self._content_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._toc.clear()

    def _show_message(self, text: str) -> None:
        self._clear_content()
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._content_layout.addWidget(label)
        self._content_layout.addStretch(1)

    def _show_placeholder(self) -> None:
        self._label.setText("(no file)")
        self._show_message(PLACEHOLDER_TEXT)

    def _on_open_button_clicked(self) -> None:
        if self._tempui_bound:
            self._save_as()
        else:
            self._open_file()

    def _open_file(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open Markdown File", str(self._last_dir), MARKDOWN_FILTER
        )
        if filename:
            self.set_file(Path(filename))

    def set_file(self, path: Path) -> None:
        """Point the widget at `path`: render it and watch it for
        changes. Public so other widgets can open a file here
        programmatically, matching the plain Markdown widget."""
        self._tempui_bound = False
        self._open_button.setText("Open")
        self._current_path = path
        self._last_dir = path.parent
        self._watcher.watch(path)
        self._reload()
        self._edit_button.setEnabled(True)
        self.refresh_external_path_status()

    def _edit_current_file(self) -> None:
        """TODO da4f9c0: reuses the same shared editor-or-scrap service
        Project Files' own double-click fallback chain (TODO efdad99)
        uses, rather than a second copy of that logic."""
        if self._current_path is None:
            return
        opener = current_context.get_editor_or_scrap_opener()
        if opener is not None:
            opener(self._current_path)

    def set_tempui_content(self, label: str, content: str) -> None:
        """Renders `content` directly (TODO 9743419) -- a tempui
        `Markdown <label>` file's own content *is* the markdown, unlike
        `OpenMarkdown`'s pointer-to-an-external-file shape. Switches
        this instance into tempui-bound mode: "Open" becomes "Save As",
        since there's no "open a different file" concept for a
        tempui-bound instance."""
        self._watcher.stop()
        self._current_path = None
        self._tempui_bound = True
        self._tempui_content = content
        self._open_button.setText("Save As")
        self._edit_button.setEnabled(False)
        self._label.setText(label or "(tempui)")
        base_dir = current_context.get_current_desk_directory() or Path.home()
        self._render(content, base_dir)
        self.refresh_external_path_status()

    def _save_as(self) -> None:
        directory = current_context.get_current_desk_directory() or Path.cwd()
        first_line = self._tempui_content.splitlines()[0] if self._tempui_content else ""
        default_target = directory / f"{_slugify(first_line)}.md"
        filename, _ = QFileDialog.getSaveFileName(
            self, "Save As", str(default_target), MARKDOWN_FILTER
        )
        if not filename:
            return
        target = Path(filename)
        try:
            target.write_text(self._tempui_content)
        except OSError as error:
            logger.error("Failed to save tempui content to %s", target, exc_info=True)
            # Desk-internal popups service (TODO 359684f), not a
            # QMessageBox parented to self -- that used to render as a
            # real top-level window whose position didn't account for
            # the canvas's own zoom/pan transform.
            opener = current_context.get_popup_opener()
            if opener is not None:
                opener("Save As", f"Could not save: {error}", ["OK"], "OK")
            return
        opener = current_context.get_widget_opener()
        if opener is None:
            return
        new_widget = opener("markdown")
        if new_widget is not None and hasattr(new_widget, "set_file"):
            new_widget.set_file(target)

    def refresh_external_path_status(self) -> None:
        """Re-emits `external_path_changed` for the currently loaded file
        (TODO a053e3a) -- called here after every load, and once more by
        DeskWindow right after wiring the signal, since the file may
        already have been loaded before that connection existed.

        Wrapped defensively (TODO 810a5d6): this is a purely cosmetic
        titlebar feature reached from a Qt-signal-invoked slot chain
        where an uncaught exception is fatal to the whole process in
        this PyQt6 setup -- see plans/isolate-hot-reload-crash.md and
        LEARNINGS.md."""
        try:
            is_external = self._current_path is not None and current_context.path_is_external(
                self._current_path
            )
        except Exception:
            logger.error("Failed to compute external-path status for %s", self._current_path, exc_info=True)
            return
        self.external_path_changed.emit(is_external)

    def _reload(self) -> None:
        path = self._current_path
        if path is None:
            self._show_placeholder()
            return
        self._label.setText(path.name)
        try:
            text = path.read_text()
        except FileNotFoundError:
            self._show_message(f"`{path.name}` no longer exists.")
            return
        except OSError as error:
            self._show_message(f"Could not read `{path.name}`: {error}.")
            return
        self._render(text, path.parent)

    def _render(self, text: str, base_dir: Path) -> None:
        self._clear_content()

        preamble, sections = _build_sections(_split_blocks(text))
        for block in preamble:
            self._content_layout.addWidget(_build_block_widget(block, base_dir))
        for section in sections:
            section_widget = _SectionWidget(section, base_dir)
            self._content_layout.addWidget(section_widget)
            toc_item = QTreeWidgetItem([section.title or "(untitled section)"])
            self._toc.addTopLevelItem(toc_item)
            self._populate_toc(toc_item, section_widget)
        self._content_layout.addStretch(1)
        self._toc.expandAll()

    def _populate_toc(self, toc_item: QTreeWidgetItem, section_widget: _SectionWidget) -> None:
        # Stashed via Qt's own item data slot, not a Python-side id()->
        # widget dict: PyQt can hand back a freshly-allocated wrapper
        # object for the same underlying C++ QTreeWidgetItem on a later
        # access (e.g. from the itemClicked signal), which would silently
        # break an id()-keyed lookup.
        toc_item.setData(0, Qt.ItemDataRole.UserRole, section_widget)
        for child_widget in section_widget.child_widgets:
            child_item = QTreeWidgetItem([child_widget.section.title or "(untitled section)"])
            toc_item.addChild(child_item)
            self._populate_toc(child_item, child_widget)

    def _on_toc_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        section_widget = item.data(0, Qt.ItemDataRole.UserRole)
        if section_widget is None:
            return
        ancestor = section_widget._parent_section_widget
        while ancestor is not None:
            ancestor.set_expanded(True)
            ancestor = ancestor._parent_section_widget
        self._scroll.ensureWidgetVisible(section_widget)

    # -- widget-local storage (TODO fb76057/02eda20) ---------------------

    def get_widget_local_storage(self) -> dict:
        # _current_path is already None whenever tempui-bound (set in
        # set_tempui_content) -- a tempui-bound instance is re-bound
        # fresh from the tempui file itself on every reload, so
        # persisting a path here would be actively wrong, not just
        # redundant.
        return {"path": persist_path(self._current_path)} if self._current_path else {}

    def set_widget_local_storage(self, data: dict) -> None:
        path = resolve_persisted_path(data.get("path"))
        if path is not None:
            self.set_file(path)


def build() -> QWidget:
    return MarkdownWidget()
