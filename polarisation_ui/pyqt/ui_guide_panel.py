# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'guide_panel.ui'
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
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)


class Ui_GuidePanel(object):
    def setupUi(self, GuidePanel):
        if not GuidePanel.objectName():
            GuidePanel.setObjectName("GuidePanel")
        GuidePanel.resize(325, 420)
        self.verticalLayout = QVBoxLayout(GuidePanel)
        self.verticalLayout.setSpacing(6)
        self.verticalLayout.setObjectName("verticalLayout")
        self.verticalLayout.setContentsMargins(5, 5, 5, 5)
        self.valueProgress = QLabel(GuidePanel)
        self.valueProgress.setObjectName("valueProgress")
        self.valueProgress.setWordWrap(True)

        self.verticalLayout.addWidget(self.valueProgress)

        self.valueTitle = QLabel(GuidePanel)
        self.valueTitle.setObjectName("valueTitle")
        font = QFont()
        font.setBold(True)
        self.valueTitle.setFont(font)
        self.valueTitle.setWordWrap(True)

        self.verticalLayout.addWidget(self.valueTitle)

        self.valueHint = QLabel(GuidePanel)
        self.valueHint.setObjectName("valueHint")
        self.valueHint.setWordWrap(True)

        self.verticalLayout.addWidget(self.valueHint)

        self.valueNext = QLabel(GuidePanel)
        self.valueNext.setObjectName("valueNext")
        self.valueNext.setEnabled(False)
        self.valueNext.setWordWrap(True)

        self.verticalLayout.addWidget(self.valueNext)

        self.valueIssues = QLabel(GuidePanel)
        self.valueIssues.setObjectName("valueIssues")
        self.valueIssues.setStyleSheet(
            "QLabel#valueIssues { border: 1px solid palette(highlight); border-radius: 3px; background: palette(alternate-base); }"
        )
        self.valueIssues.setTextFormat(Qt.TextFormat.RichText)
        self.valueIssues.setWordWrap(True)
        self.valueIssues.setMargin(4)

        self.verticalLayout.addWidget(self.valueIssues)

        self.layoutButtons = QHBoxLayout()
        self.layoutButtons.setSpacing(6)
        self.layoutButtons.setObjectName("layoutButtons")
        self.buttonShow = QPushButton(GuidePanel)
        self.buttonShow.setObjectName("buttonShow")

        self.layoutButtons.addWidget(self.buttonShow)

        self.buttonSkip = QPushButton(GuidePanel)
        self.buttonSkip.setObjectName("buttonSkip")

        self.layoutButtons.addWidget(self.buttonSkip)

        self.spacerButtons = QSpacerItem(
            0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )

        self.layoutButtons.addItem(self.spacerButtons)

        self.buttonOverview = QPushButton(GuidePanel)
        self.buttonOverview.setObjectName("buttonOverview")
        self.buttonOverview.setCheckable(True)

        self.layoutButtons.addWidget(self.buttonOverview)

        self.verticalLayout.addLayout(self.layoutButtons)

        self.frameOverview = QFrame(GuidePanel)
        self.frameOverview.setObjectName("frameOverview")
        self.layoutOverview = QVBoxLayout(self.frameOverview)
        self.layoutOverview.setSpacing(6)
        self.layoutOverview.setObjectName("layoutOverview")
        self.layoutOverview.setContentsMargins(0, 0, 0, 0)
        self.valueSteps = QLabel(self.frameOverview)
        self.valueSteps.setObjectName("valueSteps")
        self.valueSteps.setTextFormat(Qt.TextFormat.RichText)
        self.valueSteps.setWordWrap(True)

        self.layoutOverview.addWidget(self.valueSteps)

        self.labelExperiments = QLabel(self.frameOverview)
        self.labelExperiments.setObjectName("labelExperiments")
        self.labelExperiments.setFont(font)

        self.layoutOverview.addWidget(self.labelExperiments)

        self.valueExperiments = QLabel(self.frameOverview)
        self.valueExperiments.setObjectName("valueExperiments")
        self.valueExperiments.setTextFormat(Qt.TextFormat.RichText)
        self.valueExperiments.setWordWrap(True)

        self.layoutOverview.addWidget(self.valueExperiments)

        self.verticalLayout.addWidget(self.frameOverview)

        self.retranslateUi(GuidePanel)

        QMetaObject.connectSlotsByName(GuidePanel)

    # setupUi

    def retranslateUi(self, GuidePanel):
        GuidePanel.setTitle(QCoreApplication.translate("GuidePanel", "Anleitung", None))
        # if QT_CONFIG(tooltip)
        self.buttonShow.setToolTip(
            QCoreApplication.translate(
                "GuidePanel",
                "Das Bedienelement f\u00fcr diesen Schritt einblenden und den Hinweis daneben anzeigen",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.buttonShow.setText(QCoreApplication.translate("GuidePanel", "Zeigen", None))
        # if QT_CONFIG(tooltip)
        self.buttonSkip.setToolTip(
            QCoreApplication.translate(
                "GuidePanel",
                "Diesen optionalen Schritt f\u00fcr das aktuelle Experiment \u00fcberspringen",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.buttonSkip.setText(QCoreApplication.translate("GuidePanel", "\u00dcberspringen", None))
        # if QT_CONFIG(tooltip)
        self.buttonOverview.setToolTip(
            QCoreApplication.translate(
                "GuidePanel",
                "Alle Schritte des Experiments und den Stand aller Experimente ein- oder ausblenden",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.buttonOverview.setText(QCoreApplication.translate("GuidePanel", "Ablauf", None))
        self.labelExperiments.setText(
            QCoreApplication.translate("GuidePanel", "Experimente dieser Sitzung", None)
        )

    # retranslateUi
