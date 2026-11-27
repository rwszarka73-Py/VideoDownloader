"""Form1 - your code for this form (like Form1.vb).

The layout lives in form1.ui. PyStudio regenerates ui_form1.py from it
automatically - don't edit ui_form1.py by hand (like Form1.Designer.vb).
"""
import os

from PySide6.QtCore import QEvent, QSettings, QStandardPaths, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFileDialog, QMenu, QMessageBox, QProgressBar,
                               QTreeWidgetItem)

import components
import jobs
import pystudio_runtime
import theme
from pystudio_runtime import Form
from ui_form1 import Ui_Form1

MEDIA_FILTER = ("Audio and video (*.mp4 *.mkv *.webm *.mov *.avi *.flv *.wmv *.m4v *.ts *.mpg *.mpeg *.3gp "
                "*.mp3 *.m4a *.aac *.opus *.ogg *.oga *.flac *.wav *.wma *.alac *.aiff);;All files (*)")
# Download list columns
D_TITLE, D_AS, D_PROG, D_SIZE, D_SPEED, D_ETA, D_STATUS = range(7)
# Convert list columns
C_FILE, C_LEN, C_TO, C_PROG, C_STATUS = range(5)
# Components list columns
T_TOOL, T_STATUS, T_VER, T_PATH = range(4)


class _StatusThread(QThread):
    """Reads the tools' versions without freezing the window (yt-dlp takes a second to answer)."""
    ready = Signal(list)

    def run(self):
        self.ready.emit(components.status())


class Form1(Form):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.ui = Ui_Form1()
        self.ui.setupUi(self)   # builds the controls (like InitializeComponent)
        self._tab_pages_design_size()
        pystudio_runtime.setup_form(self)   # Anchor, StartPosition, FormBorderStyle...

        self.settings = QSettings("VideoDownloader", "VideoDownloader")
        self.queue = []          # download rows: dict(item, bar, url, options, job, state, files)
        self.conv = []           # convert rows: dict(item, bar, path, length, job, state, out)
        self.conv_running = False
        self.installer = None
        self.status_thread = None
        self.tool_rows = {}
        self.first_check = True
        self._prepare_controls()
        self._load_settings()

        # Event wiring - double-click a control in the designer to add one here
        self.ui.videoRadio.toggled.connect(self.videoRadio_toggled)
        self.ui.formatCombo.currentTextChanged.connect(self.formatCombo_currentTextChanged)
        self.ui.pasteButton.clicked.connect(self.pasteButton_clicked)
        self.ui.clearUrlsButton.clicked.connect(self.clearUrlsButton_clicked)
        self.ui.browseButton.clicked.connect(self.browseButton_clicked)
        self.ui.openFolderButton.clicked.connect(self.openFolderButton_clicked)
        self.ui.downloadButton.clicked.connect(self.downloadButton_clicked)
        self.ui.cancelButton.clicked.connect(self.cancelButton_clicked)
        self.ui.removeButton.clicked.connect(self.removeButton_clicked)
        self.ui.clearDoneButton.clicked.connect(self.clearDoneButton_clicked)
        self.ui.simulSpin.valueChanged.connect(self.simulSpin_valueChanged)
        self.ui.queueList.itemDoubleClicked.connect(self.queueList_itemDoubleClicked)
        self.ui.convAudioRadio.toggled.connect(self.convAudioRadio_toggled)
        self.ui.convFormatCombo.currentTextChanged.connect(self.convFormatCombo_currentTextChanged)
        self.ui.sameFolderCheck.toggled.connect(self.sameFolderCheck_toggled)
        self.ui.addFilesButton.clicked.connect(self.addFilesButton_clicked)
        self.ui.removeFilesButton.clicked.connect(self.removeFilesButton_clicked)
        self.ui.clearFilesButton.clicked.connect(self.clearFilesButton_clicked)
        self.ui.convBrowseButton.clicked.connect(self.convBrowseButton_clicked)
        self.ui.convOpenButton.clicked.connect(self.convOpenButton_clicked)
        self.ui.convertButton.clicked.connect(self.convertButton_clicked)
        self.ui.convCancelButton.clicked.connect(self.convCancelButton_clicked)
        self.ui.installButton.clicked.connect(self.installButton_clicked)
        self.ui.installAllButton.clicked.connect(self.installAllButton_clicked)
        self.ui.checkCompButton.clicked.connect(self.checkCompButton_clicked)
        self.ui.compFolderButton.clicked.connect(self.compFolderButton_clicked)
        self.ui.clearLogButton.clicked.connect(self.clearLogButton_clicked)
        self.ui.copyLogButton.clicked.connect(self.copyLogButton_clicked)

        self._update_buttons()
        QTimer.singleShot(0, self.refresh_components)

    # ================================================================== setup
    def _tab_pages_design_size(self):
        """Anchors on TabControl pages need each page's size at design time. Qt only sizes the pages
        once the window is laid out, so lay it out off screen first and record that size."""
        self.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.show()
        self.hide()
        self.setAttribute(Qt.WA_DontShowOnScreen, False)
        size = self.ui.tabControl1.currentWidget().size()
        for i in range(self.ui.tabControl1.count()):
            self.ui.tabControl1.widget(i).setProperty("designSize", f"{size.width()},{size.height()}")

    def _prepare_controls(self):
        ui = self.ui
        ui.logBox.setReadOnly(True)
        ui.logBox.setLineWrapMode(ui.logBox.LineWrapMode.NoWrap)
        ui.logBox.setMaximumBlockCount(5000)
        ui.rateSpin.setSpecialValueText("No limit")
        ui.rateSpin.setSuffix(" KB/s")
        ui.cookiesCombo.addItems(jobs.BROWSERS)
        ui.nameCombo.addItems(list(jobs.NAME_TEMPLATES))
        ui.urlBox.setTabChangesFocus(True)
        for lst, widths in ((ui.queueList, [330, 110, 140, 80, 90, 60]),
                            (ui.convertList, [420, 70, 90, 150])):
            for i, w in enumerate(widths):
                lst.setColumnWidth(i, w)
            lst.header().setStretchLastSection(True)
            lst.setSelectionMode(lst.SelectionMode.ExtendedSelection)
            lst.setUniformRowHeights(True)
        ui.componentsList.setColumnWidth(T_TOOL, 90)
        ui.componentsList.setColumnWidth(T_STATUS, 260)
        ui.componentsList.setColumnWidth(T_VER, 150)
        ui.componentsList.header().setStretchLastSection(True)
        for name in components.NAMES:
            it = QTreeWidgetItem(ui.componentsList, [name, "Checking...", "", ""])
            it.setToolTip(T_TOOL, components.PURPOSE[name])
            self.tool_rows[name] = it
        ui.componentsList.setCurrentItem(self.tool_rows["yt-dlp"])
        # right-click menu on the download list
        ui.queueList.setContextMenuPolicy(Qt.CustomContextMenu)
        ui.queueList.customContextMenuRequested.connect(self._queue_menu)
        # drag files onto the Convert list
        ui.convertList.setAcceptDrops(True)
        ui.convertList.viewport().setAcceptDrops(True)
        ui.convertList.viewport().installEventFilter(self)
        QShortcut(QKeySequence("Ctrl+Return"), ui.urlBox, activated=self.downloadButton_clicked)
        self.statusBar().showMessage("Ready")

    def _load_settings(self):
        s, ui = self.settings, self.ui
        downloads = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation) or os.path.expanduser("~")
        ui.folderBox.setText(s.value("folder", downloads))
        ui.convFolderBox.setText(s.value("convFolder", downloads))
        audio = s.value("audio", False, bool)
        ui.audioRadio.setChecked(audio)
        ui.videoRadio.setChecked(not audio)
        self._fill_download_combos()
        for key, box in (("thumbnail", ui.embedThumbCheck), ("metadata", ui.metadataCheck),
                         ("subs", ui.subsCheck), ("playlist", ui.playlistCheck), ("h264", ui.h264Check),
                         ("keep", ui.keepCheck), ("playlistFolder", ui.playlistFolderCheck),
                         ("sameFolder", ui.sameFolderCheck), ("copy", ui.copyCheck)):
            box.setChecked(s.value(key, box.isChecked(), bool))
        ui.simulSpin.setValue(s.value("simul", 2, int))
        ui.rateSpin.setValue(s.value("rate", 0, int))
        ui.cookiesCombo.setCurrentText(s.value("cookies", "None"))
        ui.nameCombo.setCurrentText(s.value("name", "Title"))
        ui.extraArgsBox.setText(s.value("extra", ""))
        conv_audio = s.value("convAudio", True, bool)
        ui.convAudioRadio.setChecked(conv_audio)
        ui.convVideoRadio.setChecked(not conv_audio)
        self._fill_convert_combos()
        self.sameFolderCheck_toggled(ui.sameFolderCheck.isChecked())
        geo = s.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)

    def _save_settings(self):
        s, ui = self.settings, self.ui
        mode = "audio" if ui.audioRadio.isChecked() else "video"
        s.setValue(f"{mode}Format", ui.formatCombo.currentText())
        s.setValue(f"{mode}Quality", ui.qualityCombo.currentText())
        cmode = "convAudio" if ui.convAudioRadio.isChecked() else "convVideo"
        s.setValue(f"{cmode}Format", ui.convFormatCombo.currentText())
        s.setValue(f"{cmode}Quality", ui.convQualityCombo.currentText())
        for key, value in (("folder", ui.folderBox.text()), ("convFolder", ui.convFolderBox.text()),
                           ("audio", ui.audioRadio.isChecked()), ("thumbnail", ui.embedThumbCheck.isChecked()),
                           ("metadata", ui.metadataCheck.isChecked()), ("subs", ui.subsCheck.isChecked()),
                           ("playlist", ui.playlistCheck.isChecked()), ("h264", ui.h264Check.isChecked()),
                           ("keep", ui.keepCheck.isChecked()), ("playlistFolder", ui.playlistFolderCheck.isChecked()),
                           ("sameFolder", ui.sameFolderCheck.isChecked()), ("copy", ui.copyCheck.isChecked()),
                           ("simul", ui.simulSpin.value()), ("rate", ui.rateSpin.value()),
                           ("cookies", ui.cookiesCombo.currentText()), ("name", ui.nameCombo.currentText()),
                           ("extra", ui.extraArgsBox.text()), ("convAudio", ui.convAudioRadio.isChecked()),
                           ("geometry", self.saveGeometry())):
            s.setValue(key, value)

    def _fill(self, combo, items, value):
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(items)
        combo.setCurrentText(value if value in items else items[0])
        combo.blockSignals(False)

    def _fill_download_combos(self):
        ui, s = self.ui, self.settings
        audio = ui.audioRadio.isChecked()
        if audio:
            self._fill(ui.formatCombo, jobs.AUDIO_FORMATS, s.value("audioFormat", "mp3"))
            self._fill(ui.qualityCombo, jobs.AUDIO_QUALITY, s.value("audioQuality", "Best"))
        else:
            self._fill(ui.formatCombo, jobs.VIDEO_FORMATS, s.value("videoFormat", "mp4"))
            self._fill(ui.qualityCombo, jobs.VIDEO_QUALITY, s.value("videoQuality", "1080p"))
        ui.subsCheck.setEnabled(not audio)
        self.formatCombo_currentTextChanged(ui.formatCombo.currentText())

    def _fill_convert_combos(self):
        ui, s = self.ui, self.settings
        if ui.convAudioRadio.isChecked():
            self._fill(ui.convFormatCombo, jobs.AUDIO_FORMATS, s.value("convAudioFormat", "mp3"))
            self._fill(ui.convQualityCombo, jobs.AUDIO_QUALITY, s.value("convAudioQuality", "Best"))
        else:
            self._fill(ui.convFormatCombo, jobs.CONVERT_VIDEO_FORMATS, s.value("convVideoFormat", "mp4"))
            self._fill(ui.convQualityCombo, jobs.CONVERT_VIDEO_QUALITY,
                       s.value("convVideoQuality", "Same as original"))
        self.convFormatCombo_currentTextChanged(ui.convFormatCombo.currentText())

    # ================================================================== helpers
    def log(self, text):
        self.ui.logBox.appendPlainText(text)

    def _bar(self, tree, item, column):
        bar = QProgressBar()
        bar.setRange(0, 1000)
        bar.setValue(0)
        bar.setTextVisible(True)
        bar.setFormat("")
        bar.setFixedHeight(18)
        tree.setItemWidget(item, column, bar)
        return bar

    @staticmethod
    def _set_bar(bar, pct):
        if pct < 0:
            return
        bar.setValue(int(pct * 10))
        bar.setFormat(f"{pct:.1f}%")

    @staticmethod
    def _color(item, column, color):
        item.setForeground(column, QBrush(QColor(color)))

    def _open(self, path):
        if path and os.path.exists(path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        else:
            self.statusBar().showMessage(f"Not found: {path}", 5000)

    def _ensure_folder(self, box):
        folder = os.path.expanduser(box.text().strip())
        if not folder:
            QMessageBox.warning(self, "Video Downloader", "Choose a folder to save to first.")
            return ""
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "Video Downloader", f"Can't use that folder:\n{e}")
            return ""
        return folder

    def _need_tools(self, names, what):
        missing = [n for n in names if not components.find(n)[0]]
        if not missing:
            return True
        r = QMessageBox.question(self, "Video Downloader",
                                 f"{what} needs {' and '.join(missing)}, which isn't installed yet.\n\n"
                                 "Download and install it now? (It's free, about 1-2 minutes.)")
        if r == QMessageBox.Yes:
            self.ui.tabControl1.setCurrentWidget(self.ui.componentsPage)
            self.install(missing)
        return False

    def _update_buttons(self):
        ui = self.ui
        running = any(r["state"] == "running" for r in self.queue)
        waiting = any(r["state"] in ("running", "queued") for r in self.queue)
        ui.cancelButton.setEnabled(waiting)
        ui.convertButton.setEnabled(not self.conv_running and bool(self.conv))
        ui.convCancelButton.setEnabled(self.conv_running)
        busy = self.installer is not None and self.installer.isRunning()
        for b in (ui.installButton, ui.installAllButton, ui.checkCompButton):
            b.setEnabled(not busy and not running and not self.conv_running)
        # overall progress of this batch
        rows = [r for r in self.queue if r["state"] != "canceled"]
        if rows:
            total = sum(100 if r["state"] in ("done", "error") else max(0.0, r.get("pct", 0.0)) for r in rows)
            ui.progressBar1.setValue(int(total / len(rows)))
        else:
            ui.progressBar1.setValue(0)

    # ================================================================== Download tab
    def videoRadio_toggled(self, checked):
        if self.ui.formatCombo.count():
            old = "audio" if checked else "video"       # remember what the other mode had
            self.settings.setValue(f"{old}Format", self.ui.formatCombo.currentText())
            self.settings.setValue(f"{old}Quality", self.ui.qualityCombo.currentText())
        self._fill_download_combos()

    def formatCombo_currentTextChanged(self, text):
        ui = self.ui
        audio = ui.audioRadio.isChecked()
        ui.qualityCombo.setEnabled(not (audio and text in jobs.LOSSLESS))
        ui.embedThumbCheck.setEnabled(text not in ("wav", "webm", "aac"))
        ui.h264Check.setEnabled(not audio and text == "mp4")

    def pasteButton_clicked(self):
        text = QApplication.clipboard().text().strip()
        if not text:
            self.statusBar().showMessage("The clipboard is empty", 4000)
            return
        cur = self.ui.urlBox.toPlainText().rstrip()
        self.ui.urlBox.setPlainText((cur + "\n" if cur else "") + text)

    def clearUrlsButton_clicked(self):
        self.ui.urlBox.clear()

    def browseButton_clicked(self):
        d = QFileDialog.getExistingDirectory(self, "Save downloads to", self.ui.folderBox.text())
        if d:
            self.ui.folderBox.setText(d)

    def openFolderButton_clicked(self):
        self._open(os.path.expanduser(self.ui.folderBox.text().strip()))

    def _options(self, folder):
        ui = self.ui
        return {"folder": folder, "audio": ui.audioRadio.isChecked(), "format": ui.formatCombo.currentText(),
                "quality": ui.qualityCombo.currentText(), "thumbnail": ui.embedThumbCheck.isChecked()
                and ui.embedThumbCheck.isEnabled(), "metadata": ui.metadataCheck.isChecked(),
                "subs": ui.subsCheck.isChecked() and ui.subsCheck.isEnabled(),
                "playlist": ui.playlistCheck.isChecked(), "h264": ui.h264Check.isChecked(),
                "keep": ui.keepCheck.isChecked(), "playlist_folder": ui.playlistFolderCheck.isChecked(),
                "name": ui.nameCombo.currentText(), "cookies": ui.cookiesCombo.currentText(),
                "rate": ui.rateSpin.value(), "extra": ui.extraArgsBox.text()}

    def downloadButton_clicked(self):
        urls = []
        for line in self.ui.urlBox.toPlainText().split():
            line = line.strip().strip("<>\"'")
            if line and line not in urls and ("." in line or line.startswith(("ytsearch", "http"))):
                urls.append(line)
        if not urls:
            if not any(r["state"] == "queued" for r in self.queue):
                QMessageBox.information(self, "Video Downloader", "Paste a video or playlist link first.")
            self._pump()
            return
        if not self._need_tools(["yt-dlp", "ffmpeg"], "Downloading"):
            return
        folder = self._ensure_folder(self.ui.folderBox)
        if not folder:
            return
        opts = self._options(folder)
        as_text = f"{opts['format'].upper()} {opts['quality'] if opts['quality'] != 'Best' else ''}".strip()
        for url in urls:
            item = QTreeWidgetItem(self.ui.queueList, [url, as_text, "", "", "", "", "Waiting"])
            item.setToolTip(D_TITLE, url)
            row = {"item": item, "url": url, "options": opts, "job": None, "state": "queued", "files": [],
                   "pct": 0.0}
            row["bar"] = self._bar(self.ui.queueList, item, D_PROG)
            self.queue.append(row)
        self.ui.urlBox.clear()
        self._save_settings()
        self._pump()

    def _pump(self):
        """Start waiting downloads, up to 'At once' at a time."""
        running = sum(1 for r in self.queue if r["state"] == "running")
        for row in self.queue:
            if running >= self.ui.simulSpin.value():
                break
            if row["state"] == "queued":
                self._start_download(row)
                running += 1
        self._update_buttons()

    def _start_download(self, row):
        job = jobs.DownloadJob(row["url"], row["options"], self)
        row["job"], row["state"] = job, "running"
        it = row["item"]
        job.title.connect(lambda t, it=it: (it.setText(D_TITLE, t), it.setToolTip(D_TITLE, f"{t}\n{row['url']}")))
        job.status.connect(lambda s, it=it: it.setText(D_STATUS, s))
        job.progress.connect(lambda p, size, speed, eta, row=row: self._dl_progress(row, p, size, speed, eta))
        job.log.connect(self.log)
        job.finished.connect(lambda ok, msg, row=row: self._dl_finished(row, ok, msg))
        self._color(it, D_STATUS, theme.TEXT)
        self.log(f"--- {row['url']}")
        job.start()

    def _dl_progress(self, row, pct, size, speed, eta):
        it = row["item"]
        self._set_bar(row["bar"], pct)
        row["pct"] = max(pct, 0.0)
        it.setText(D_SIZE, size)
        it.setText(D_SPEED, speed)
        it.setText(D_ETA, eta)
        self._update_buttons()

    def _dl_finished(self, row, ok, msg):
        it, job = row["item"], row["job"]
        row["files"] = job.files
        it.setText(D_SPEED, "")
        it.setText(D_ETA, "")
        if ok:
            row["state"] = "done"
            self._set_bar(row["bar"], 100.0)
            n = len(job.files)
            it.setText(D_STATUS, msg or ("Done" if n <= 1 else f"Done ({n} files)"))
            self._color(it, D_STATUS, theme.OK if not msg else theme.WARN)
            if job.files:
                it.setToolTip(D_STATUS, "\n".join(job.files))
                if it.text(D_TITLE) == row["url"]:
                    it.setText(D_TITLE, os.path.splitext(os.path.basename(job.files[0]))[0])
            self.statusBar().showMessage(f"Saved: {job.files[-1]}" if job.files else "Done", 8000)
        else:
            row["state"] = "canceled" if msg == "Canceled" else "error"
            it.setText(D_STATUS, msg)
            it.setToolTip(D_STATUS, msg)
            self._color(it, D_STATUS, theme.MUTED if msg == "Canceled" else theme.ERROR)
            self.log(f"!!! {row['url']}: {msg}")
        job.deleteLater()
        row["job"] = None
        self._pump()
        if not any(r["state"] in ("running", "queued") for r in self.queue):
            done = sum(1 for r in self.queue if r["state"] == "done")
            if done:
                self.statusBar().showMessage(f"All downloads finished ({done} done)", 10000)

    def _selected_rows(self, rows, tree):
        sel = set(id(i) for i in tree.selectedItems())
        return [r for r in rows if id(r["item"]) in sel]

    def cancelButton_clicked(self):
        rows = self._selected_rows(self.queue, self.ui.queueList) or self.queue
        for row in rows:
            if row["state"] == "queued":
                row["state"] = "canceled"
                row["item"].setText(D_STATUS, "Canceled")
                self._color(row["item"], D_STATUS, theme.MUTED)
            elif row["state"] == "running":
                row["item"].setText(D_STATUS, "Canceling...")
                row["job"].cancel()
        self._update_buttons()

    def removeButton_clicked(self):
        for row in self._selected_rows(self.queue, self.ui.queueList):
            if row["state"] == "running":
                continue               # cancel it first
            self._remove_row(self.queue, self.ui.queueList, row)
        self._update_buttons()

    def clearDoneButton_clicked(self):
        for row in [r for r in self.queue if r["state"] in ("done", "canceled", "error")]:
            self._remove_row(self.queue, self.ui.queueList, row)
        self._update_buttons()

    def _remove_row(self, rows, tree, row):
        rows.remove(row)
        tree.takeTopLevelItem(tree.indexOfTopLevelItem(row["item"]))

    def simulSpin_valueChanged(self, value):
        self._pump()

    def queueList_itemDoubleClicked(self, item, column):
        row = next((r for r in self.queue if r["item"] is item), None)
        if row and row["files"]:
            self._open(row["files"][0])

    def _queue_menu(self, pos):
        item = self.ui.queueList.itemAt(pos)
        row = next((r for r in self.queue if r["item"] is item), None)
        if row is None:
            return
        m = QMenu(self)
        files = [f for f in row["files"] if os.path.exists(f)]
        a_play = m.addAction("Play / Open")
        a_folder = m.addAction("Show in Folder")
        a_conv = m.addAction("Convert...")
        m.addSeparator()
        a_retry = m.addAction("Try Again")
        a_copy = m.addAction("Copy Link")
        for a in (a_play, a_folder, a_conv):
            a.setEnabled(bool(files))
        a_retry.setEnabled(row["state"] in ("error", "canceled"))
        chosen = m.exec(self.ui.queueList.viewport().mapToGlobal(pos))
        if chosen is a_play:
            self._open(files[0])
        elif chosen is a_folder:
            self._open(os.path.dirname(files[0]))
        elif chosen is a_conv:
            self.add_convert_files(files)
            self.ui.tabControl1.setCurrentWidget(self.ui.convertPage)
        elif chosen is a_retry:
            row["state"] = "queued"
            row["pct"] = 0.0
            self._set_bar(row["bar"], 0.0)
            row["bar"].setFormat("")
            row["item"].setText(D_STATUS, "Waiting")
            self._color(row["item"], D_STATUS, theme.TEXT)
            self._pump()
        elif chosen is a_copy:
            QApplication.clipboard().setText(row["url"])

    # ================================================================== Convert tab
    def convAudioRadio_toggled(self, checked):
        if self.ui.convFormatCombo.count():
            old = "convVideo" if checked else "convAudio"
            self.settings.setValue(f"{old}Format", self.ui.convFormatCombo.currentText())
            self.settings.setValue(f"{old}Quality", self.ui.convQualityCombo.currentText())
        self._fill_convert_combos()

    def convFormatCombo_currentTextChanged(self, text):
        ui = self.ui
        audio = ui.convAudioRadio.isChecked()
        ui.convQualityCombo.setEnabled(not (audio and text in jobs.LOSSLESS))
        ui.copyCheck.setEnabled(not audio and text not in ("gif", "avi", "webm"))
        for r in self.conv:
            if r["state"] not in ("done", "running"):
                r["item"].setText(C_TO, text.upper())

    def sameFolderCheck_toggled(self, checked):
        for w in (self.ui.convFolderBox, self.ui.convBrowseButton, self.ui.convFolderLabel):
            w.setEnabled(not checked)

    def eventFilter(self, obj, event):
        if obj is self.ui.convertList.viewport():
            if event.type() in (QEvent.DragEnter, QEvent.DragMove) and event.mimeData().hasUrls():
                event.acceptProposedAction()
                return True
            if event.type() == QEvent.Drop and event.mimeData().hasUrls():
                paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
                expanded = []
                for p in paths:
                    if os.path.isdir(p):
                        for dirpath, _d, names in os.walk(p):
                            expanded += [os.path.join(dirpath, n) for n in sorted(names)]
                    else:
                        expanded.append(p)
                self.add_convert_files(expanded)
                event.acceptProposedAction()
                return True
        return super().eventFilter(obj, event)

    def add_convert_files(self, paths):
        have = {r["path"] for r in self.conv}
        for p in paths:
            if not os.path.isfile(p) or p in have:
                continue
            have.add(p)
            item = QTreeWidgetItem(self.ui.convertList,
                                   [os.path.basename(p), "", self.ui.convFormatCombo.currentText().upper(), "", "Ready"])
            item.setToolTip(C_FILE, p)
            row = {"item": item, "path": p, "length": 0.0, "job": None, "state": "ready", "out": ""}
            row["bar"] = self._bar(self.ui.convertList, item, C_PROG)
            self.conv.append(row)
            jobs.probe_length(p, lambda sec, row=row: self._got_length(row, sec), self)
        self._update_buttons()

    def _got_length(self, row, seconds):
        row["length"] = seconds
        if seconds and row in self.conv:
            row["item"].setText(C_LEN, jobs.fmt_time(seconds))

    def addFilesButton_clicked(self):
        start = self.settings.value("lastAddDir", self.ui.folderBox.text())
        files, _f = QFileDialog.getOpenFileNames(self, "Add files to convert", start, MEDIA_FILTER)
        if files:
            self.settings.setValue("lastAddDir", os.path.dirname(files[0]))
            self.add_convert_files(files)

    def removeFilesButton_clicked(self):
        for row in self._selected_rows(self.conv, self.ui.convertList):
            if row["state"] != "running":
                self._remove_row(self.conv, self.ui.convertList, row)
        self._update_buttons()

    def clearFilesButton_clicked(self):
        for row in [r for r in self.conv if r["state"] != "running"]:
            self._remove_row(self.conv, self.ui.convertList, row)
        self._update_buttons()

    def convBrowseButton_clicked(self):
        d = QFileDialog.getExistingDirectory(self, "Save converted files to", self.ui.convFolderBox.text())
        if d:
            self.ui.convFolderBox.setText(d)

    def convOpenButton_clicked(self):
        if self.ui.sameFolderCheck.isChecked():
            done = [r for r in self.conv if r["out"]]
            target = os.path.dirname(done[-1]["out"]) if done else \
                (os.path.dirname(self.conv[0]["path"]) if self.conv else "")
        else:
            target = os.path.expanduser(self.ui.convFolderBox.text().strip())
        self._open(target)

    def convertButton_clicked(self):
        todo = [r for r in self.conv if r["state"] != "done"] or self.conv
        if not todo:
            return
        if not self._need_tools(["ffmpeg"], "Converting"):
            return
        folder = ""
        if not self.ui.sameFolderCheck.isChecked():
            folder = self._ensure_folder(self.ui.convFolderBox)
            if not folder:
                return
        ui = self.ui
        self.conv_settings = (ui.convAudioRadio.isChecked(), ui.convFormatCombo.currentText(),
                              ui.convQualityCombo.currentText(), ui.copyCheck.isChecked() and ui.copyCheck.isEnabled(),
                              folder)
        for r in todo:
            r["state"] = "queued"
            r["item"].setText(C_TO, self.conv_settings[1].upper())
            r["item"].setText(C_STATUS, "Waiting")
            self._color(r["item"], C_STATUS, theme.TEXT)
        self.conv_running = True
        self.conv_stop = False
        self._save_settings()
        self._next_convert()

    def _next_convert(self):
        row = None if self.conv_stop else next((r for r in self.conv if r["state"] == "queued"), None)
        if row is None:
            self.conv_running = False
            for r in self.conv:
                if r["state"] == "queued":
                    r["state"] = "ready"
                    r["item"].setText(C_STATUS, "Ready")
            done = [r for r in self.conv if r["state"] == "done"]
            if not self.conv_stop:
                self.ui.convProgressBar.setValue(100)
            self.statusBar().showMessage(f"Conversion finished ({len(done)} of {len(self.conv)} files)", 10000)
            self._update_buttons()
            return
        audio, fmt, quality, copy, folder = self.conv_settings
        dst = jobs.output_path(row["path"], fmt, folder)
        job = jobs.ConvertJob(row["path"], dst, audio, fmt, quality, copy, self)
        row["job"], row["state"], row["out"] = job, "running", dst
        it = row["item"]
        it.setText(C_STATUS, "Converting...")
        job.log.connect(self.log)
        job.duration.connect(lambda s, row=row: self._got_length(row, s))
        job.progress.connect(lambda p, row=row: self._conv_progress(row, p))
        job.finished.connect(lambda ok, msg, row=row: self._conv_finished(row, ok, msg))
        self.log(f"--- Converting {row['path']} -> {dst}")
        self._update_buttons()
        job.start()

    def _conv_progress(self, row, pct):
        self._set_bar(row["bar"], pct)
        done = sum(1 for r in self.conv if r["state"] == "done")
        total = sum(1 for r in self.conv if r["state"] in ("done", "running", "queued"))
        self.ui.convProgressBar.setValue(int((done * 100 + pct) / max(1, total)))

    def _conv_finished(self, row, ok, msg):
        it = row["item"]
        if ok:
            row["state"] = "done"
            self._set_bar(row["bar"], 100.0)
            it.setText(C_STATUS, "Done")
            it.setToolTip(C_STATUS, row["out"])
            self._color(it, C_STATUS, theme.OK)
        else:
            row["state"] = "error" if msg != "Canceled" else "ready"
            row["out"] = ""
            it.setText(C_STATUS, msg)
            it.setToolTip(C_STATUS, msg)
            self._color(it, C_STATUS, theme.ERROR if msg != "Canceled" else theme.MUTED)
        row["job"].deleteLater()
        row["job"] = None
        self._next_convert()

    def convCancelButton_clicked(self):
        self.conv_stop = True
        for r in self.conv:
            if r["state"] == "running" and r["job"]:
                r["job"].cancel()

    # ================================================================== Components tab
    def refresh_components(self):
        if self.status_thread is not None and self.status_thread.isRunning():
            return
        for it in self.tool_rows.values():
            it.setText(T_STATUS, "Checking...")
        self.status_thread = _StatusThread(self)
        self.status_thread.ready.connect(self._show_components)
        self.status_thread.start()

    def _show_components(self, rows):
        missing = []
        for name, purpose, where, ver, path in rows:
            it = self.tool_rows[name]
            if path:
                it.setText(T_STATUS, "Installed" + (" (system copy)" if where == "system" else ""))
                self._color(it, T_STATUS, theme.OK)
            else:
                it.setText(T_STATUS, "Not installed - " + purpose.lower())
                self._color(it, T_STATUS, theme.WARN)
                missing.append(name)
            it.setText(T_VER, ver)
            it.setText(T_PATH, path)
            it.setToolTip(T_PATH, path)
        if self.first_check:
            self.first_check = False
            needed = [n for n in missing if n in ("yt-dlp", "ffmpeg")]
            if needed:
                self.ui.tabControl1.setCurrentWidget(self.ui.componentsPage)
                r = QMessageBox.question(self, "Video Downloader",
                                         "Welcome! Video Downloader needs a few free tools before it can "
                                         f"download and convert:\n\n    {', '.join(missing)}\n\n"
                                         "Download and install them now? (about 1-2 minutes)")
                if r == QMessageBox.Yes:
                    self.install(missing)

    def install(self, names):
        if self.installer is not None and self.installer.isRunning():
            return
        if any(r["state"] == "running" for r in self.queue) or self.conv_running:
            QMessageBox.information(self, "Video Downloader", "Wait for downloads and conversions to finish first.")
            return
        self.installer = components.Installer(names, self)
        self.installer.progress.connect(self._install_progress)
        self.installer.done.connect(self._install_done)
        self.installer.log.connect(self.log)
        self.installer.finished.connect(self._install_finished)
        for n in names:
            self.tool_rows[n].setText(T_STATUS, "Waiting...")
            self._color(self.tool_rows[n], T_STATUS, theme.TEXT)
        self.installer.start()
        self._update_buttons()

    def _install_progress(self, name, pct, text):
        self.tool_rows[name].setText(T_STATUS, text + (f"  ({pct}%)" if pct >= 0 else ""))
        self.statusBar().showMessage(text)

    def _install_done(self, name, ok, msg):
        self.log(msg)
        it = self.tool_rows[name]
        it.setText(T_STATUS, "Installed" if ok else "Failed: " + msg.split(": ", 1)[-1])
        self._color(it, T_STATUS, theme.OK if ok else theme.ERROR)
        if not ok:
            QMessageBox.warning(self, "Video Downloader", f"Couldn't install {name}:\n\n{msg}")

    def _install_finished(self):
        self.statusBar().showMessage("Tools are up to date", 6000)
        self.installer = None
        self._update_buttons()
        self.refresh_components()

    def installButton_clicked(self):
        it = self.ui.componentsList.currentItem()
        names = [i.text(T_TOOL) for i in self.ui.componentsList.selectedItems()] or ([it.text(T_TOOL)] if it else [])
        if names:
            self.install(names)

    def installAllButton_clicked(self):
        self.install(components.NAMES)

    def checkCompButton_clicked(self):
        self.refresh_components()

    def compFolderButton_clicked(self):
        self._open(components.tools_dir())

    # ================================================================== Log tab
    def clearLogButton_clicked(self):
        self.ui.logBox.clear()

    def copyLogButton_clicked(self):
        QApplication.clipboard().setText(self.ui.logBox.toPlainText())
        self.statusBar().showMessage("Log copied", 3000)

    # ================================================================== closing
    def closeEvent(self, event):
        busy = [r for r in self.queue if r["state"] == "running"]
        if busy or self.conv_running:
            r = QMessageBox.question(self, "Video Downloader",
                                     "Downloads or conversions are still running. Stop them and quit?")
            if r != QMessageBox.Yes:
                event.ignore()
                return
            for row in busy:
                row["job"].cancel()
            self.convCancelButton_clicked()
        if self.installer is not None:
            self.installer.stop()
            self.installer.wait(5000)
        self._save_settings()
        super().closeEvent(event)
