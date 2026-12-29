"""Explicit, version-scoped exchange of real ratings, separate from app updates."""
from collections import Counter
from pathlib import Path

from qt_compat import C, W
from editor import Choice, button, confirm, row
from profiles import valid_profile_id
from theme import label, separator
from data_remote import DataRemote, RemoteError
from data_sync import sync_blocker, sync_version
from records import scan_real


class _Job(C.QThread):
    progress = C.pyqtSignal(str)

    def __init__(self, parent, operation):
        super().__init__(parent)
        self.operation = operation
        self.error = ""
        self.result = None

    def run(self):
        try:
            self.result = self.operation(self.progress.emit)
        except (RemoteError, ValueError) as exc:
            self.error = str(exc) or "无法校验记录，请检查记录后重试。"
        except OSError:
            self.error = "未能读写文件或连接网络，请检查数据目录、网络和磁盘空间后重试。"
        except Exception:
            # An unexpected transport exception can contain a full request.
            self.error = "同步未完成，请重新连接并核对材料版本和记录。"
        finally:
            self.operation = None


def _note(text=""):
    tip = label(text)
    tip.setWordWrap(True)
    return tip


class SyncDialog(W.QDialog):
    def __init__(self, root, records, selected="", parent=None):
        super().__init__(parent)
        self.root = Path(root)
        self.remote = None
        self.job = None
        self.changed_version = ""
        self.setWindowTitle("数据同步")
        self.setWindowFlag(C.Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setMinimumWidth(520)
        self.resize(612, 460)
        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        layout.addLayout(row(label("团队数据同步", "title"), None, label("GitHub  ·  私有仓库")))
        layout.addWidget(label("silentcaty / Odor_RatingPilot-Data"))
        self.token = W.QLineEdit()
        self.token.setEchoMode(W.QLineEdit.EchoMode.Password)
        self.token.setAccessibleName("仅本次连接使用的 GitHub 访问令牌")
        self.token.setPlaceholderText("已登录 GitHub CLI 可留空，或粘贴本人的访问令牌")
        self.connect_button = button("连接私有库", self.connect_remote)
        layout.addLayout(row(self.token, self.connect_button))
        layout.addWidget(separator())
        self.versions = Choice()
        self.versions.setAccessibleName("要同步的材料版本")
        self.versions.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.versions.setMinimumContentsLength(12)
        self.counts = _note()
        version_row = row(label("材料版本", "section"), self.versions)
        version_row.setStretch(1, 1)
        layout.addLayout(version_row)
        layout.addWidget(self.counts)
        self.modes = Choice()
        self.modes.setAccessibleName("传输方向")
        self.modes.setMinimumWidth(146)
        for title, key in (("双向同步", "both"), ("仅上传", "upload"), ("仅下载", "download")):
            self.modes.addItem(title, key)
        self.direction = _note()
        mode_row = row(self.modes, self.direction)
        mode_row.setStretch(1, 1)
        layout.addLayout(mode_row)
        layout.addWidget(_note("仅同步所选版本的真实实验记录，含被试编号、时间、气流量、材料、评分和记忆回答。"
                               "演示、原始呼吸波形和设备日志留在本机。"))
        path = _note("本机目录  " + str(self.root))
        path.setToolTip(str(self.root))
        layout.addWidget(path)
        layout.addStretch(1)
        self.status = _note()
        self.status.setMinimumHeight(36)
        self.status.setTextInteractionFlags(C.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.close_button = button("关闭", self.reject)
        self.go = button("开始同步", self.start_sync, "primary")
        layout.addLayout(row(None, self.close_button, self.go))
        for b in self.findChildren(W.QPushButton):
            b.setAutoDefault(False)
        self.versions.currentIndexChanged.connect(self.update_choice)
        self.modes.currentIndexChanged.connect(self.update_choice)
        self.versions.activated.connect(self.clear_result)
        self.modes.activated.connect(self.clear_result)
        self.token.textEdited.connect(self.credentials_changed)
        self.show_versions(records, [], selected)
        self.message("先连接私有库，可查看其他电脑已上传的版本。令牌不会保存到文件。")

    def message(self, text, error=False):
        self.status.setStyleSheet("color:#a03b1b;" if error else "color:#31557c;")
        self.status.setText(text)

    def credentials_changed(self):
        if self.remote is not None:
            self.remote = None
            self.connect_button.setText("连接私有库")
            self.message("请重新连接，确认当前账号可以访问私有库。")
            self.update_choice()

    def clear_result(self):
        if self.remote:
            self.message("已连接。请核对材料版本和同步方向。")

    def show_versions(self, records, online, selected):
        self.local = Counter()
        self.names = {}
        self.blocked = {}
        for record in records:
            key = record.version_id
            if not valid_profile_id(key) or record.simulated:
                continue
            self.names.setdefault(key, record.version)
            issue = sync_blocker(record)
            if issue:
                self.blocked.setdefault(key, Counter())[issue] += 1
            else:
                self.local[key] += 1
        self.cloud = {}
        for item in online:
            key = item["id"]
            if valid_profile_id(key):
                self.names.setdefault(key, item["name"] or key)
                self.cloud[key] = item["count"]
        self.versions.blockSignals(True)
        self.versions.clear()
        for key, name in self.names.items():
            self.versions.addItem(f"{name}   ·   {key}" if name != key else key, key)
        self.versions.setCurrentIndex(max(0, self.versions.findData(selected)))
        self.versions.blockSignals(False)
        self.update_choice()

    def update_choice(self):
        key = self.versions.currentData()
        mode = self.modes.currentData()
        self.versions.setToolTip(self.versions.currentText())
        local = self.local[key]
        online = self.cloud.get(key, 0)
        remote = f"私有库 {online} 条" if self.remote else "私有库未连接"
        reasons = "、".join(f"{n} 批{reason}" for reason, n in self.blocked.get(key, {}).items())
        summary = f"本机可同步 {local} 条    ·    {remote}"
        if reasons:
            summary += f"\n暂不上传　{reasons}"
        self.counts.setWordWrap(True)
        self.counts.setText(summary if key else "暂无可同步的实验记录")
        title, explanation = {
            "both": ("开始同步", "上传本机新增记录，再下载其他电脑的记录，自动去重。"),
            "upload": ("上传数据", "将此版本新增的记录存入私有库，供团队使用。"),
            "download": ("下载合并", "只将私有库的新记录合并到本机，不上传数据。")
        }[mode]
        self.direction.setText(explanation)
        self.go.setText(title)
        available = {"upload": local, "download": online, "both": local or online}[mode]
        self.go.setEnabled(bool(self.remote and available and not self.job))

    def _start(self, operation, on_success, text):
        self.message(text)
        self.job = worker = _Job(self, operation)
        controls = (self.versions, self.modes, self.token, self.connect_button, self.close_button)
        for widget in controls:
            widget.setEnabled(False)
        self.go.setEnabled(False)

        def done():
            self.job = None
            for widget in controls:
                widget.setEnabled(True)
            if worker.error:
                self.message(worker.error, True)
            else:
                on_success(worker.result)
            self.update_choice()
            worker.deleteLater()
        worker.progress.connect(self.message)
        worker.finished.connect(done)
        worker.start()

    def connect_remote(self):
        token = self.token.text().strip()
        self.token.clear()
        self.remote = None
        selected = self.versions.currentData()
        self.connect_button.setText("连接私有库")
        self.update_choice()
        root = self.root

        def connect(progress):
            remote = DataRemote(token)
            return remote, remote.versions(), scan_real(root)

        def connected(result):
            self.remote, online, records = result
            self.connect_button.setText("重新连接")
            self.show_versions(records, online, selected)
            self.message("已连接。请选择材料版本和同步方向。" if self.names else
                         "已连接。两边都没有可同步记录，请先在采集电脑完成一次真实实验。")
        self._start(connect, connected, "正在核实私有库并读取材料版本…")

    def start_sync(self):
        key, mode = self.versions.currentData(), self.modes.currentData()
        if not key or self.job or not self.remote:
            return
        if not self.local[key]:
            # A run could finish between showing the counts and checking the files.
            # Never upload data when no upload was confirmed.
            mode = "download"
        if mode != "download":
            if not confirm(self, "确认向私有库上传", f"{self.names[key]}\n版本 ID   {key}\n\n"
                           "此版本全部可同步记录中的被试编号、实验时间、气流量、材料、评分和记忆回答将对仓库成员可见。"
                           "请确认已获准共享，且未使用真实姓名。已有记录仅补充缺失的气流量。"):
                return
        remote = self.remote
        root = self.root
        self.changed_version = key  # Even a partial transfer can add complete local runs.

        def transfer(progress):
            online = remote.versions()  # Don't reuse a snapshot from a long-open dialog.
            result = sync_version(root, key, remote, mode, progress)
            try:
                records = scan_real(root)
                names = [r.version for r in records if r.version_id == key]
                # The successful commit has already updated this index. No need to
                # make a second series of GitHub requests after saving the data.
                online = [entry for entry in online if entry["id"] != key]
                online.append(dict(id=key, name=names[0] if names else key, count=len(remote.index(key))))
                return result, online, records
            except (RemoteError, OSError, ValueError):
                return result, None, None

        def received(result):
            text, online, records = result
            if online is None:
                self.remote = None
                self.message(text + "  数量未刷新，请重新连接。", True)
                return
            self.show_versions(records, online, key)
            self.message(text + "  关闭后可点「评分分析」查看。")
        self._start(transfer, received, "正在核对记录…")

    def reject(self):
        if not self.job:
            self.remote = None
            self.token.clear()
            super().reject()

    def closeEvent(self, event):
        if self.job:
            event.ignore()
        else:
            super().closeEvent(event)
