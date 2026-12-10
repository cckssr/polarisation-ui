# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'guide_bar.ui'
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
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSpacerItem,
    QToolButton,
    QWidget,
)

from polarisation_ui.ui.widgets.elided_label import ElidedLabel


class Ui_GuideBar(object):
    def setupUi(self, GuideBar):
        if not GuideBar.objectName():
            GuideBar.setObjectName("GuideBar")
        GuideBar.resize(640, 24)
        self.horizontalLayout = QHBoxLayout(GuideBar)
        self.horizontalLayout.setSpacing(6)
        self.horizontalLayout.setObjectName("horizontalLayout")
        self.horizontalLayout.setContentsMargins(0, 0, 0, 0)
        self.valueStep = QLabel(GuideBar)
        self.valueStep.setObjectName("valueStep")
        font = QFont()
        font.setBold(True)
        self.valueStep.setFont(font)

        self.horizontalLayout.addWidget(self.valueStep)

        self.valueText = ElidedLabel(GuideBar)
        self.valueText.setObjectName("valueText")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.valueText.sizePolicy().hasHeightForWidth())
        self.valueText.setSizePolicy(sizePolicy)

        self.horizontalLayout.addWidget(self.valueText)

        self.buttonShow = QToolButton(GuideBar)
        self.buttonShow.setObjectName("buttonShow")

        self.horizontalLayout.addWidget(self.buttonShow)

        self.buttonSkip = QToolButton(GuideBar)
        self.buttonSkip.setObjectName("buttonSkip")

        self.horizontalLayout.addWidget(self.buttonSkip)

        self.horizontalSpacer = QSpacerItem(
            0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )

        self.horizontalLayout.addItem(self.horizontalSpacer)

        self.retranslateUi(GuideBar)

        QMetaObject.connectSlotsByName(GuideBar)

    # setupUi

    def retranslateUi(self, GuideBar):
        # if QT_CONFIG(tooltip)
        self.buttonShow.setToolTip(
            QCoreApplication.translate(
                "GuideBar",
                "Das Bedienelement f\u00fcr diesen Schritt einblenden und den Hinweis dazu anzeigen",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.buttonShow.setText(QCoreApplication.translate("GuideBar", "Zeigen", None))
        # if QT_CONFIG(tooltip)
        self.buttonSkip.setToolTip(
            QCoreApplication.translate(
                "GuideBar", "Diesen optionalen Schritt \u00fcberspringen", None
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.buttonSkip.setText(QCoreApplication.translate("GuideBar", "\u00dcberspringen", None))
        pass

    # retranslateUi
