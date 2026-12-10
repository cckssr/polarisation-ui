# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'guide_hint.ui'
##
## Created by: Qt User Interface Compiler version 6.11.1
##
## WARNING! All changes made in this file will be lost when recompiling UI file!
################################################################################

from PySide6.QtCore import (
    QCoreApplication,
    QDate,
    QDateTime,
    QLocale,
    QMetaObject,
    QObject,
    QPoint,
    QRect,
    QSize,
    QTime,
    QUrl,
    Qt,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QCursor,
    QFont,
    QFontDatabase,
    QGradient,
    QIcon,
    QImage,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPalette,
    QPixmap,
    QRadialGradient,
    QTransform,
)
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget


class Ui_GuideHint(object):
    def setupUi(self, GuideHint):
        if not GuideHint.objectName():
            GuideHint.setObjectName("GuideHint")
        GuideHint.resize(340, 90)
        GuideHint.setStyleSheet(
            "#GuideHint { background-color: palette(base); border: 2px solid palette(highlight); border-radius: 6px; }\n"
            "#GuideHint QLabel { color: palette(text); background: transparent; border: none; }"
        )
        self.verticalLayout = QVBoxLayout(GuideHint)
        self.verticalLayout.setSpacing(6)
        self.verticalLayout.setObjectName("verticalLayout")
        self.verticalLayout.setContentsMargins(12, 10, 12, 10)
        self.valueTitle = QLabel(GuideHint)
        self.valueTitle.setObjectName("valueTitle")
        font = QFont()
        font.setBold(True)
        self.valueTitle.setFont(font)
        self.valueTitle.setWordWrap(True)

        self.verticalLayout.addWidget(self.valueTitle)

        self.valueHint = QLabel(GuideHint)
        self.valueHint.setObjectName("valueHint")
        self.valueHint.setWordWrap(True)

        self.verticalLayout.addWidget(self.valueHint)

        self.retranslateUi(GuideHint)

        QMetaObject.connectSlotsByName(GuideHint)

    # setupUi

    def retranslateUi(self, GuideHint):
        pass

    # retranslateUi
