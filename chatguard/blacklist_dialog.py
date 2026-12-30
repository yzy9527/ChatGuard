from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout, QWidget,
)


class BlacklistDialog(QDialog):
    """Edit the same keyword list as the file watcher. No separate copy on disk."""

    def __init__(self, save):
        super().__init__()
        self._save = save
        self._names = []
        self.setWindowTitle("黑名单管理 · ChatGuard")
        self.setMinimumSize(420, 420)
        self.resize(470, 530)
        self.setStyleSheet("""
            QDialog {background: #f6f8fa;}
            QWidget {color: #243342; font: 14px "Microsoft YaHei UI";}
            QLabel#heading {font-size: 20px; font-weight: 600;}
            QLabel#note {font-size: 12px; color: #546475;}
            QLineEdit, QListWidget {background: white; border: 1px solid #d7dee4;
                border-radius: 7px; padding: 7px;}
            QLineEdit:focus {border-color: #148462;}
            QPushButton {padding: 7px 17px; border-radius: 6px; background: #e4ebef;}
            QPushButton:hover {background: #d8e3e9;}
            QPushButton#add {color: white; background: #137658;}
            QPushButton#add:hover {background: #0e6047;}
            QPushButton#remove {color: #9c4141; background: transparent; padding: 4px 10px;}
            QPushButton#remove:hover {background: #fcecec;}
            QListWidget::item {border-bottom: 1px solid #edf1f4;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        layout.addWidget(QLabel("黑名单管理", objectName="heading"))
        layout.addWidget(QLabel("会话名称包含任一关键词时，发送前需要再次确认。", objectName="note"))
        row = QHBoxLayout()
        self.entry = QLineEdit(placeholderText="输入关键词，按 Enter 添加")
        self.entry.returnPressed.connect(self._add)
        row.addWidget(self.entry)
        add = QPushButton("添加", objectName="add", autoDefault=False)
        add.clicked.connect(self._add)
        row.addWidget(add)
        layout.addLayout(row)
        self.search = QLineEdit(placeholderText="搜索已有关键词", clearButtonEnabled=True)
        self.search.textChanged.connect(self._populate)
        layout.addWidget(self.search)
        self.items = QListWidget()
        self.items.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.items)
        footer = QHBoxLayout()
        self.status = QLabel(objectName="note")
        self.status.setWordWrap(True)
        footer.addWidget(self.status, 1)
        done = QPushButton("完成", autoDefault=False)
        done.clicked.connect(self.accept)
        footer.addWidget(done)
        layout.addLayout(footer)

    def update_names(self, names):
        self._names = list(names)
        self._populate()

    def _populate(self):
        self.items.clear()
        query = self.search.text().strip().casefold()
        for name in self._names:
            if query not in name.casefold():
                continue
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(6, 5, 0, 5)
            label = QLabel(name, textFormat=Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            line.addWidget(label, 1)
            remove = QPushButton("删除", objectName="remove", autoDefault=False)
            remove.clicked.connect(lambda _, value=name: self._remove(value))
            line.addWidget(remove)
            item = QListWidgetItem(self.items)
            item.setSizeHint(row.sizeHint())
            self.items.setItemWidget(item, row)
        self.status.setText(f"显示 {self.items.count()} / {len(self._names)} 项 · 修改自动保存")

    def _add(self):
        value = self.entry.text().strip()
        if not value:
            self.status.setText("请先输入关键词")
            return
        if any("".join(value.split()) == "".join(n.split()) for n in self._names):
            self.status.setText("关键词已存在")
            return
        if self._commit([*self._names, value]):
            self.entry.clear()
            self.search.clear()
            self.items.scrollToBottom()
            self.entry.setFocus()

    def _remove(self, value):
        self._commit([n for n in self._names if n != value])

    def _commit(self, names):
        if not self._save(names):
            self.status.setText("未保存，请检查配置或刷新后重试")
            return False
        self.update_names(names)
        return True

