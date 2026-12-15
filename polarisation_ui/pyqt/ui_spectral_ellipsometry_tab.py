# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'spectral_ellipsometry_tab.ui'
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
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpacerItem,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from polarisation_ui.ui.widgets.elided_label import ElidedLabel
from polarisation_ui.ui.widgets.spectral_pair_plot import SpectralPairPlot
from polarisation_ui.ui.widgets.spectrum_plot import SpectrumPlot


class Ui_SpectralEllipsometryTab(object):
    def setupUi(self, SpectralEllipsometryTab):
        if not SpectralEllipsometryTab.objectName():
            SpectralEllipsometryTab.setObjectName("SpectralEllipsometryTab")
        SpectralEllipsometryTab.resize(1218, 1072)
        self.layoutMain = QGridLayout(SpectralEllipsometryTab)
        self.layoutMain.setObjectName("layoutMain")
        self.layoutMain.setContentsMargins(0, 10, 0, 0)
        self.tabPlots = QTabWidget(SpectralEllipsometryTab)
        self.tabPlots.setObjectName("tabPlots")
        self.tabPageSpectrum = QWidget()
        self.tabPageSpectrum.setObjectName("tabPageSpectrum")
        self.layoutSpectrum = QVBoxLayout(self.tabPageSpectrum)
        self.layoutSpectrum.setObjectName("layoutSpectrum")
        self.layoutSpectrum.setContentsMargins(0, 0, 0, 0)
        self.spectrumPlot = SpectrumPlot(self.tabPageSpectrum)
        self.spectrumPlot.setObjectName("spectrumPlot")

        self.layoutSpectrum.addWidget(self.spectrumPlot)

        self.tabPlots.addTab(self.tabPageSpectrum, "")
        self.tabPagePsiDelta = QWidget()
        self.tabPagePsiDelta.setObjectName("tabPagePsiDelta")
        self.layoutPsiDelta = QVBoxLayout(self.tabPagePsiDelta)
        self.layoutPsiDelta.setObjectName("layoutPsiDelta")
        self.layoutPsiDelta.setContentsMargins(0, 0, 0, 0)
        self.psiDeltaPlot = SpectralPairPlot(self.tabPagePsiDelta)
        self.psiDeltaPlot.setObjectName("psiDeltaPlot")

        self.layoutPsiDelta.addWidget(self.psiDeltaPlot)

        self.tabPlots.addTab(self.tabPagePsiDelta, "")
        self.tabPageNk = QWidget()
        self.tabPageNk.setObjectName("tabPageNk")
        self.layoutNk = QVBoxLayout(self.tabPageNk)
        self.layoutNk.setObjectName("layoutNk")
        self.layoutNk.setContentsMargins(0, 0, 0, 0)
        self.nkPlot = SpectralPairPlot(self.tabPageNk)
        self.nkPlot.setObjectName("nkPlot")

        self.layoutNk.addWidget(self.nkPlot)

        self.tabPlots.addTab(self.tabPageNk, "")

        self.layoutMain.addWidget(self.tabPlots, 0, 0, 1, 1)

        self.tableScans = QTableWidget(SpectralEllipsometryTab)
        if self.tableScans.columnCount() < 6:
            self.tableScans.setColumnCount(6)
        self.tableScans.setObjectName("tableScans")
        self.tableScans.setMinimumSize(QSize(0, 110))
        self.tableScans.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tableScans.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tableScans.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tableScans.verticalHeader().setVisible(False)

        self.layoutMain.addWidget(self.tableScans, 1, 0, 1, 1)

        self.scrollSide = QScrollArea(SpectralEllipsometryTab)
        self.scrollSide.setObjectName("scrollSide")
        sizePolicy = QSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        sizePolicy.setHorizontalStretch(0)
        sizePolicy.setVerticalStretch(0)
        sizePolicy.setHeightForWidth(self.scrollSide.sizePolicy().hasHeightForWidth())
        self.scrollSide.setSizePolicy(sizePolicy)
        self.scrollSide.setMinimumSize(QSize(310, 0))
        self.scrollSide.setFrameShape(QFrame.Shape.NoFrame)
        self.scrollSide.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scrollSide.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scrollSide.setWidgetResizable(True)
        self.contentSide = QWidget()
        self.contentSide.setObjectName("contentSide")
        self.contentSide.setGeometry(QRect(0, 0, 310, 1600))
        self.layoutSide = QVBoxLayout(self.contentSide)
        self.layoutSide.setObjectName("layoutSide")
        self.layoutSide.setContentsMargins(0, 0, 0, 0)
        self.groupSpectrometer = QGroupBox(self.contentSide)
        self.groupSpectrometer.setObjectName("groupSpectrometer")
        self.layoutSpectrometer = QGridLayout(self.groupSpectrometer)
        self.layoutSpectrometer.setObjectName("layoutSpectrometer")
        self.comboDevice = QComboBox(self.groupSpectrometer)
        self.comboDevice.setObjectName("comboDevice")
        sizePolicy1 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        sizePolicy1.setHorizontalStretch(0)
        sizePolicy1.setVerticalStretch(0)
        sizePolicy1.setHeightForWidth(self.comboDevice.sizePolicy().hasHeightForWidth())
        self.comboDevice.setSizePolicy(sizePolicy1)

        self.layoutSpectrometer.addWidget(self.comboDevice, 0, 0, 1, 1)

        self.buttonRefreshDevices = QPushButton(self.groupSpectrometer)
        self.buttonRefreshDevices.setObjectName("buttonRefreshDevices")

        self.layoutSpectrometer.addWidget(self.buttonRefreshDevices, 0, 1, 1, 1)

        self.buttonConnect = QPushButton(self.groupSpectrometer)
        self.buttonConnect.setObjectName("buttonConnect")

        self.layoutSpectrometer.addWidget(self.buttonConnect, 1, 0, 1, 1)

        self.buttonDisconnect = QPushButton(self.groupSpectrometer)
        self.buttonDisconnect.setObjectName("buttonDisconnect")

        self.layoutSpectrometer.addWidget(self.buttonDisconnect, 1, 1, 1, 1)

        self.layoutDeviceInfo = QHBoxLayout()
        self.layoutDeviceInfo.setObjectName("layoutDeviceInfo")
        self.labelDeviceInfo = QLabel(self.groupSpectrometer)
        self.labelDeviceInfo.setObjectName("labelDeviceInfo")

        self.layoutDeviceInfo.addWidget(self.labelDeviceInfo)

        self.valueDeviceInfo = ElidedLabel(self.groupSpectrometer)
        self.valueDeviceInfo.setObjectName("valueDeviceInfo")
        sizePolicy2 = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        sizePolicy2.setHorizontalStretch(0)
        sizePolicy2.setVerticalStretch(0)
        sizePolicy2.setHeightForWidth(self.valueDeviceInfo.sizePolicy().hasHeightForWidth())
        self.valueDeviceInfo.setSizePolicy(sizePolicy2)

        self.layoutDeviceInfo.addWidget(self.valueDeviceInfo)

        self.layoutSpectrometer.addLayout(self.layoutDeviceInfo, 2, 0, 1, 2)

        self.layoutSide.addWidget(self.groupSpectrometer)

        self.groupAcquisition = QGroupBox(self.contentSide)
        self.groupAcquisition.setObjectName("groupAcquisition")
        self.layoutAcquisition = QFormLayout(self.groupAcquisition)
        self.layoutAcquisition.setObjectName("layoutAcquisition")
        self.labelIntegration = QLabel(self.groupAcquisition)
        self.labelIntegration.setObjectName("labelIntegration")

        self.layoutAcquisition.setWidget(0, QFormLayout.ItemRole.LabelRole, self.labelIntegration)

        self.spinIntegration = QDoubleSpinBox(self.groupAcquisition)
        self.spinIntegration.setObjectName("spinIntegration")
        self.spinIntegration.setMinimum(0.010000000000000)
        self.spinIntegration.setMaximum(59000.000000000000000)
        self.spinIntegration.setValue(10.000000000000000)
        self.spinIntegration.setDecimals(3)
        self.spinIntegration.setSingleStep(1.000000000000000)

        self.layoutAcquisition.setWidget(0, QFormLayout.ItemRole.FieldRole, self.spinIntegration)

        self.labelAverages = QLabel(self.groupAcquisition)
        self.labelAverages.setObjectName("labelAverages")

        self.layoutAcquisition.setWidget(1, QFormLayout.ItemRole.LabelRole, self.labelAverages)

        self.spinAverages = QSpinBox(self.groupAcquisition)
        self.spinAverages.setObjectName("spinAverages")
        self.spinAverages.setMinimum(1)
        self.spinAverages.setMaximum(10000)
        self.spinAverages.setValue(1)

        self.layoutAcquisition.setWidget(1, QFormLayout.ItemRole.FieldRole, self.spinAverages)

        self.labelPeak = QLabel(self.groupAcquisition)
        self.labelPeak.setObjectName("labelPeak")

        self.layoutAcquisition.setWidget(2, QFormLayout.ItemRole.LabelRole, self.labelPeak)

        self.valuePeak = QLabel(self.groupAcquisition)
        self.valuePeak.setObjectName("valuePeak")

        self.layoutAcquisition.setWidget(2, QFormLayout.ItemRole.FieldRole, self.valuePeak)

        self.checkAutoAtAnalyser = QCheckBox(self.groupAcquisition)
        self.checkAutoAtAnalyser.setObjectName("checkAutoAtAnalyser")
        self.checkAutoAtAnalyser.setChecked(True)

        self.layoutAcquisition.setWidget(
            3, QFormLayout.ItemRole.SpanningRole, self.checkAutoAtAnalyser
        )

        self.buttonAutoIntegration = QPushButton(self.groupAcquisition)
        self.buttonAutoIntegration.setObjectName("buttonAutoIntegration")

        self.layoutAcquisition.setWidget(
            4, QFormLayout.ItemRole.SpanningRole, self.buttonAutoIntegration
        )

        self.checkLive = QCheckBox(self.groupAcquisition)
        self.checkLive.setObjectName("checkLive")

        self.layoutAcquisition.setWidget(5, QFormLayout.ItemRole.SpanningRole, self.checkLive)

        self.layoutSide.addWidget(self.groupAcquisition)

        self.groupDark = QGroupBox(self.contentSide)
        self.groupDark.setObjectName("groupDark")
        self.layoutDark = QFormLayout(self.groupDark)
        self.layoutDark.setObjectName("layoutDark")
        self.labelLightPort = QLabel(self.groupDark)
        self.labelLightPort.setObjectName("labelLightPort")

        self.layoutDark.setWidget(0, QFormLayout.ItemRole.LabelRole, self.labelLightPort)

        self.comboLightPort = QComboBox(self.groupDark)
        self.comboLightPort.setObjectName("comboLightPort")

        self.layoutDark.setWidget(0, QFormLayout.ItemRole.FieldRole, self.comboLightPort)

        self.checkLightOffHigh = QCheckBox(self.groupDark)
        self.checkLightOffHigh.setObjectName("checkLightOffHigh")

        self.layoutDark.setWidget(1, QFormLayout.ItemRole.SpanningRole, self.checkLightOffHigh)

        self.checkAutoDark = QCheckBox(self.groupDark)
        self.checkAutoDark.setObjectName("checkAutoDark")
        self.checkAutoDark.setChecked(True)

        self.layoutDark.setWidget(2, QFormLayout.ItemRole.SpanningRole, self.checkAutoDark)

        self.labelAutoDarkInterval = QLabel(self.groupDark)
        self.labelAutoDarkInterval.setObjectName("labelAutoDarkInterval")

        self.layoutDark.setWidget(3, QFormLayout.ItemRole.LabelRole, self.labelAutoDarkInterval)

        self.spinAutoDarkInterval = QDoubleSpinBox(self.groupDark)
        self.spinAutoDarkInterval.setObjectName("spinAutoDarkInterval")
        self.spinAutoDarkInterval.setMinimum(0.500000000000000)
        self.spinAutoDarkInterval.setMaximum(240.000000000000000)
        self.spinAutoDarkInterval.setValue(10.000000000000000)
        self.spinAutoDarkInterval.setDecimals(1)
        self.spinAutoDarkInterval.setSingleStep(1.000000000000000)

        self.layoutDark.setWidget(3, QFormLayout.ItemRole.FieldRole, self.spinAutoDarkInterval)

        self.labelDarkStatus = QLabel(self.groupDark)
        self.labelDarkStatus.setObjectName("labelDarkStatus")

        self.layoutDark.setWidget(4, QFormLayout.ItemRole.LabelRole, self.labelDarkStatus)

        self.valueDarkStatus = ElidedLabel(self.groupDark)
        self.valueDarkStatus.setObjectName("valueDarkStatus")

        self.layoutDark.setWidget(4, QFormLayout.ItemRole.FieldRole, self.valueDarkStatus)

        self.buttonTakeDark = QPushButton(self.groupDark)
        self.buttonTakeDark.setObjectName("buttonTakeDark")

        self.layoutDark.setWidget(5, QFormLayout.ItemRole.SpanningRole, self.buttonTakeDark)

        self.layoutSide.addWidget(self.groupDark)

        self.groupGeometry = QGroupBox(self.contentSide)
        self.groupGeometry.setObjectName("groupGeometry")
        self.layoutGeometry = QFormLayout(self.groupGeometry)
        self.layoutGeometry.setObjectName("layoutGeometry")
        self.labelPolariser = QLabel(self.groupGeometry)
        self.labelPolariser.setObjectName("labelPolariser")

        self.layoutGeometry.setWidget(0, QFormLayout.ItemRole.LabelRole, self.labelPolariser)

        self.spinPolariser = QDoubleSpinBox(self.groupGeometry)
        self.spinPolariser.setObjectName("spinPolariser")
        self.spinPolariser.setMinimum(-90.000000000000000)
        self.spinPolariser.setMaximum(90.000000000000000)
        self.spinPolariser.setValue(45.000000000000000)
        self.spinPolariser.setDecimals(2)
        self.spinPolariser.setSingleStep(0.500000000000000)

        self.layoutGeometry.setWidget(0, QFormLayout.ItemRole.FieldRole, self.spinPolariser)

        self.labelAnalyserOffset = QLabel(self.groupGeometry)
        self.labelAnalyserOffset.setObjectName("labelAnalyserOffset")

        self.layoutGeometry.setWidget(1, QFormLayout.ItemRole.LabelRole, self.labelAnalyserOffset)

        self.spinAnalyserOffset = QDoubleSpinBox(self.groupGeometry)
        self.spinAnalyserOffset.setObjectName("spinAnalyserOffset")
        self.spinAnalyserOffset.setMinimum(0.000000000000000)
        self.spinAnalyserOffset.setMaximum(360.000000000000000)
        self.spinAnalyserOffset.setValue(135.000000000000000)
        self.spinAnalyserOffset.setDecimals(2)
        self.spinAnalyserOffset.setSingleStep(0.500000000000000)

        self.layoutGeometry.setWidget(1, QFormLayout.ItemRole.FieldRole, self.spinAnalyserOffset)

        self.labelAmbientIndex = QLabel(self.groupGeometry)
        self.labelAmbientIndex.setObjectName("labelAmbientIndex")

        self.layoutGeometry.setWidget(2, QFormLayout.ItemRole.LabelRole, self.labelAmbientIndex)

        self.spinAmbientIndex = QDoubleSpinBox(self.groupGeometry)
        self.spinAmbientIndex.setObjectName("spinAmbientIndex")
        self.spinAmbientIndex.setMinimum(1.000000000000000)
        self.spinAmbientIndex.setMaximum(3.000000000000000)
        self.spinAmbientIndex.setValue(1.000000000000000)
        self.spinAmbientIndex.setDecimals(4)
        self.spinAmbientIndex.setSingleStep(0.001000000000000)

        self.layoutGeometry.setWidget(2, QFormLayout.ItemRole.FieldRole, self.spinAmbientIndex)

        self.labelAoi = QLabel(self.groupGeometry)
        self.labelAoi.setObjectName("labelAoi")

        self.layoutGeometry.setWidget(3, QFormLayout.ItemRole.LabelRole, self.labelAoi)

        self.spinAoi = QDoubleSpinBox(self.groupGeometry)
        self.spinAoi.setObjectName("spinAoi")
        self.spinAoi.setMinimum(0.000000000000000)
        self.spinAoi.setMaximum(89.900000000000006)
        self.spinAoi.setValue(70.000000000000000)
        self.spinAoi.setDecimals(2)
        self.spinAoi.setSingleStep(0.500000000000000)

        self.layoutGeometry.setWidget(3, QFormLayout.ItemRole.FieldRole, self.spinAoi)

        self.checkAoiFromEncoder = QCheckBox(self.groupGeometry)
        self.checkAoiFromEncoder.setObjectName("checkAoiFromEncoder")

        self.layoutGeometry.setWidget(
            4, QFormLayout.ItemRole.SpanningRole, self.checkAoiFromEncoder
        )

        self.labelLiveAoi = QLabel(self.groupGeometry)
        self.labelLiveAoi.setObjectName("labelLiveAoi")

        self.layoutGeometry.setWidget(5, QFormLayout.ItemRole.LabelRole, self.labelLiveAoi)

        self.valueLiveAoi = QLabel(self.groupGeometry)
        self.valueLiveAoi.setObjectName("valueLiveAoi")

        self.layoutGeometry.setWidget(5, QFormLayout.ItemRole.FieldRole, self.valueLiveAoi)

        self.buttonSetAoiZero = QPushButton(self.groupGeometry)
        self.buttonSetAoiZero.setObjectName("buttonSetAoiZero")

        self.layoutGeometry.setWidget(6, QFormLayout.ItemRole.SpanningRole, self.buttonSetAoiZero)

        self.labelKdcPosition = QLabel(self.groupGeometry)
        self.labelKdcPosition.setObjectName("labelKdcPosition")

        self.layoutGeometry.setWidget(7, QFormLayout.ItemRole.LabelRole, self.labelKdcPosition)

        self.valueKdcPosition = QLabel(self.groupGeometry)
        self.valueKdcPosition.setObjectName("valueKdcPosition")

        self.layoutGeometry.setWidget(7, QFormLayout.ItemRole.FieldRole, self.valueKdcPosition)

        self.layoutSide.addWidget(self.groupGeometry)

        self.groupScan = QGroupBox(self.contentSide)
        self.groupScan.setObjectName("groupScan")
        self.layoutScan = QFormLayout(self.groupScan)
        self.layoutScan.setObjectName("layoutScan")
        self.labelScanStart = QLabel(self.groupScan)
        self.labelScanStart.setObjectName("labelScanStart")

        self.layoutScan.setWidget(0, QFormLayout.ItemRole.LabelRole, self.labelScanStart)

        self.spinScanStart = QDoubleSpinBox(self.groupScan)
        self.spinScanStart.setObjectName("spinScanStart")
        self.spinScanStart.setMinimum(-360.000000000000000)
        self.spinScanStart.setMaximum(360.000000000000000)
        self.spinScanStart.setValue(0.000000000000000)
        self.spinScanStart.setDecimals(1)
        self.spinScanStart.setSingleStep(5.000000000000000)

        self.layoutScan.setWidget(0, QFormLayout.ItemRole.FieldRole, self.spinScanStart)

        self.labelScanEnd = QLabel(self.groupScan)
        self.labelScanEnd.setObjectName("labelScanEnd")

        self.layoutScan.setWidget(1, QFormLayout.ItemRole.LabelRole, self.labelScanEnd)

        self.spinScanEnd = QDoubleSpinBox(self.groupScan)
        self.spinScanEnd.setObjectName("spinScanEnd")
        self.spinScanEnd.setMinimum(-360.000000000000000)
        self.spinScanEnd.setMaximum(720.000000000000000)
        self.spinScanEnd.setValue(170.000000000000000)
        self.spinScanEnd.setDecimals(1)
        self.spinScanEnd.setSingleStep(5.000000000000000)

        self.layoutScan.setWidget(1, QFormLayout.ItemRole.FieldRole, self.spinScanEnd)

        self.labelScanStep = QLabel(self.groupScan)
        self.labelScanStep.setObjectName("labelScanStep")

        self.layoutScan.setWidget(2, QFormLayout.ItemRole.LabelRole, self.labelScanStep)

        self.spinScanStep = QDoubleSpinBox(self.groupScan)
        self.spinScanStep.setObjectName("spinScanStep")
        self.spinScanStep.setMinimum(0.500000000000000)
        self.spinScanStep.setMaximum(90.000000000000000)
        self.spinScanStep.setValue(10.000000000000000)
        self.spinScanStep.setDecimals(1)
        self.spinScanStep.setSingleStep(1.000000000000000)

        self.layoutScan.setWidget(2, QFormLayout.ItemRole.FieldRole, self.spinScanStep)

        self.labelSettleMs = QLabel(self.groupScan)
        self.labelSettleMs.setObjectName("labelSettleMs")

        self.layoutScan.setWidget(3, QFormLayout.ItemRole.LabelRole, self.labelSettleMs)

        self.spinSettleMs = QSpinBox(self.groupScan)
        self.spinSettleMs.setObjectName("spinSettleMs")
        self.spinSettleMs.setMinimum(0)
        self.spinSettleMs.setMaximum(10000)
        self.spinSettleMs.setValue(200)
        self.spinSettleMs.setSingleStep(50)

        self.layoutScan.setWidget(3, QFormLayout.ItemRole.FieldRole, self.spinSettleMs)

        self.labelScanProgress = QLabel(self.groupScan)
        self.labelScanProgress.setObjectName("labelScanProgress")

        self.layoutScan.setWidget(4, QFormLayout.ItemRole.LabelRole, self.labelScanProgress)

        self.valueScanProgress = QLabel(self.groupScan)
        self.valueScanProgress.setObjectName("valueScanProgress")

        self.layoutScan.setWidget(4, QFormLayout.ItemRole.FieldRole, self.valueScanProgress)

        self.buttonStartScan = QPushButton(self.groupScan)
        self.buttonStartScan.setObjectName("buttonStartScan")

        self.layoutScan.setWidget(5, QFormLayout.ItemRole.SpanningRole, self.buttonStartScan)

        self.buttonAbortScan = QPushButton(self.groupScan)
        self.buttonAbortScan.setObjectName("buttonAbortScan")

        self.layoutScan.setWidget(6, QFormLayout.ItemRole.SpanningRole, self.buttonAbortScan)

        self.layoutSide.addWidget(self.groupScan)

        self.groupEvaluation = QGroupBox(self.contentSide)
        self.groupEvaluation.setObjectName("groupEvaluation")
        self.layoutEvaluation = QFormLayout(self.groupEvaluation)
        self.layoutEvaluation.setObjectName("layoutEvaluation")
        self.labelBand = QLabel(self.groupEvaluation)
        self.labelBand.setObjectName("labelBand")

        self.layoutEvaluation.setWidget(0, QFormLayout.ItemRole.LabelRole, self.labelBand)

        self.containerBand = QWidget(self.groupEvaluation)
        self.containerBand.setObjectName("containerBand")
        self.layoutContainerBand = QHBoxLayout(self.containerBand)
        self.layoutContainerBand.setObjectName("layoutContainerBand")
        self.layoutContainerBand.setContentsMargins(0, 0, 0, 0)
        self.spinBandMin = QDoubleSpinBox(self.containerBand)
        self.spinBandMin.setObjectName("spinBandMin")
        self.spinBandMin.setMinimum(150.000000000000000)
        self.spinBandMin.setMaximum(1500.000000000000000)
        self.spinBandMin.setValue(420.000000000000000)
        self.spinBandMin.setDecimals(0)
        self.spinBandMin.setSingleStep(10.000000000000000)

        self.layoutContainerBand.addWidget(self.spinBandMin)

        self.spinBandMax = QDoubleSpinBox(self.containerBand)
        self.spinBandMax.setObjectName("spinBandMax")
        self.spinBandMax.setMinimum(150.000000000000000)
        self.spinBandMax.setMaximum(1500.000000000000000)
        self.spinBandMax.setValue(750.000000000000000)
        self.spinBandMax.setDecimals(0)
        self.spinBandMax.setSingleStep(10.000000000000000)

        self.layoutContainerBand.addWidget(self.spinBandMax)

        self.layoutEvaluation.setWidget(0, QFormLayout.ItemRole.FieldRole, self.containerBand)

        self.labelBinning = QLabel(self.groupEvaluation)
        self.labelBinning.setObjectName("labelBinning")

        self.layoutEvaluation.setWidget(1, QFormLayout.ItemRole.LabelRole, self.labelBinning)

        self.spinBinning = QSpinBox(self.groupEvaluation)
        self.spinBinning.setObjectName("spinBinning")
        self.spinBinning.setMinimum(1)
        self.spinBinning.setMaximum(64)
        self.spinBinning.setValue(4)

        self.layoutEvaluation.setWidget(1, QFormLayout.ItemRole.FieldRole, self.spinBinning)

        self.labelModulation = QLabel(self.groupEvaluation)
        self.labelModulation.setObjectName("labelModulation")

        self.layoutEvaluation.setWidget(2, QFormLayout.ItemRole.LabelRole, self.labelModulation)

        self.valueModulation = QLabel(self.groupEvaluation)
        self.valueModulation.setObjectName("valueModulation")

        self.layoutEvaluation.setWidget(2, QFormLayout.ItemRole.FieldRole, self.valueModulation)

        self.buttonDeleteSelected = QPushButton(self.groupEvaluation)
        self.buttonDeleteSelected.setObjectName("buttonDeleteSelected")

        self.layoutEvaluation.setWidget(
            3, QFormLayout.ItemRole.SpanningRole, self.buttonDeleteSelected
        )

        self.buttonDeleteLast = QPushButton(self.groupEvaluation)
        self.buttonDeleteLast.setObjectName("buttonDeleteLast")

        self.layoutEvaluation.setWidget(4, QFormLayout.ItemRole.SpanningRole, self.buttonDeleteLast)

        self.buttonClear = QPushButton(self.groupEvaluation)
        self.buttonClear.setObjectName("buttonClear")

        self.layoutEvaluation.setWidget(5, QFormLayout.ItemRole.SpanningRole, self.buttonClear)

        self.layoutSide.addWidget(self.groupEvaluation)

        self.groupModel = QGroupBox(self.contentSide)
        self.groupModel.setObjectName("groupModel")
        self.layoutModel = QFormLayout(self.groupModel)
        self.layoutModel.setObjectName("layoutModel")
        self.labelSubstrate = QLabel(self.groupModel)
        self.labelSubstrate.setObjectName("labelSubstrate")

        self.layoutModel.setWidget(0, QFormLayout.ItemRole.LabelRole, self.labelSubstrate)

        self.comboSubstrate = QComboBox(self.groupModel)
        self.comboSubstrate.setObjectName("comboSubstrate")

        self.layoutModel.setWidget(0, QFormLayout.ItemRole.FieldRole, self.comboSubstrate)

        self.labelSubstrateN = QLabel(self.groupModel)
        self.labelSubstrateN.setObjectName("labelSubstrateN")

        self.layoutModel.setWidget(1, QFormLayout.ItemRole.LabelRole, self.labelSubstrateN)

        self.spinSubstrateN = QDoubleSpinBox(self.groupModel)
        self.spinSubstrateN.setObjectName("spinSubstrateN")
        self.spinSubstrateN.setMinimum(1.000000000000000)
        self.spinSubstrateN.setMaximum(6.000000000000000)
        self.spinSubstrateN.setValue(3.880000000000000)
        self.spinSubstrateN.setDecimals(3)
        self.spinSubstrateN.setSingleStep(0.010000000000000)

        self.layoutModel.setWidget(1, QFormLayout.ItemRole.FieldRole, self.spinSubstrateN)

        self.labelSubstrateK = QLabel(self.groupModel)
        self.labelSubstrateK.setObjectName("labelSubstrateK")

        self.layoutModel.setWidget(2, QFormLayout.ItemRole.LabelRole, self.labelSubstrateK)

        self.spinSubstrateK = QDoubleSpinBox(self.groupModel)
        self.spinSubstrateK.setObjectName("spinSubstrateK")
        self.spinSubstrateK.setMinimum(0.000000000000000)
        self.spinSubstrateK.setMaximum(5.000000000000000)
        self.spinSubstrateK.setValue(0.020000000000000)
        self.spinSubstrateK.setDecimals(3)
        self.spinSubstrateK.setSingleStep(0.010000000000000)

        self.layoutModel.setWidget(2, QFormLayout.ItemRole.FieldRole, self.spinSubstrateK)

        self.buttonLoadSubstrate = QPushButton(self.groupModel)
        self.buttonLoadSubstrate.setObjectName("buttonLoadSubstrate")

        self.layoutModel.setWidget(3, QFormLayout.ItemRole.SpanningRole, self.buttonLoadSubstrate)

        self.valueSubstrateFile = ElidedLabel(self.groupModel)
        self.valueSubstrateFile.setObjectName("valueSubstrateFile")

        self.layoutModel.setWidget(4, QFormLayout.ItemRole.SpanningRole, self.valueSubstrateFile)

        self.labelDRange = QLabel(self.groupModel)
        self.labelDRange.setObjectName("labelDRange")

        self.layoutModel.setWidget(5, QFormLayout.ItemRole.LabelRole, self.labelDRange)

        self.containerDRange = QWidget(self.groupModel)
        self.containerDRange.setObjectName("containerDRange")
        self.layoutContainerDRange = QHBoxLayout(self.containerDRange)
        self.layoutContainerDRange.setObjectName("layoutContainerDRange")
        self.layoutContainerDRange.setContentsMargins(0, 0, 0, 0)
        self.spinDMin = QDoubleSpinBox(self.containerDRange)
        self.spinDMin.setObjectName("spinDMin")
        self.spinDMin.setMinimum(0.000000000000000)
        self.spinDMin.setMaximum(10000.000000000000000)
        self.spinDMin.setValue(0.000000000000000)
        self.spinDMin.setDecimals(0)
        self.spinDMin.setSingleStep(10.000000000000000)

        self.layoutContainerDRange.addWidget(self.spinDMin)

        self.spinDMax = QDoubleSpinBox(self.containerDRange)
        self.spinDMax.setObjectName("spinDMax")
        self.spinDMax.setMinimum(1.000000000000000)
        self.spinDMax.setMaximum(10000.000000000000000)
        self.spinDMax.setValue(1000.000000000000000)
        self.spinDMax.setDecimals(0)
        self.spinDMax.setSingleStep(10.000000000000000)

        self.layoutContainerDRange.addWidget(self.spinDMax)

        self.layoutModel.setWidget(5, QFormLayout.ItemRole.FieldRole, self.containerDRange)

        self.labelARange = QLabel(self.groupModel)
        self.labelARange.setObjectName("labelARange")

        self.layoutModel.setWidget(6, QFormLayout.ItemRole.LabelRole, self.labelARange)

        self.containerARange = QWidget(self.groupModel)
        self.containerARange.setObjectName("containerARange")
        self.layoutContainerARange = QHBoxLayout(self.containerARange)
        self.layoutContainerARange.setObjectName("layoutContainerARange")
        self.layoutContainerARange.setContentsMargins(0, 0, 0, 0)
        self.spinAMin = QDoubleSpinBox(self.containerARange)
        self.spinAMin.setObjectName("spinAMin")
        self.spinAMin.setMinimum(1.000000000000000)
        self.spinAMin.setMaximum(4.000000000000000)
        self.spinAMin.setValue(1.300000000000000)
        self.spinAMin.setDecimals(3)
        self.spinAMin.setSingleStep(0.010000000000000)

        self.layoutContainerARange.addWidget(self.spinAMin)

        self.spinAMax = QDoubleSpinBox(self.containerARange)
        self.spinAMax.setObjectName("spinAMax")
        self.spinAMax.setMinimum(1.000000000000000)
        self.spinAMax.setMaximum(4.000000000000000)
        self.spinAMax.setValue(2.000000000000000)
        self.spinAMax.setDecimals(3)
        self.spinAMax.setSingleStep(0.010000000000000)

        self.layoutContainerARange.addWidget(self.spinAMax)

        self.layoutModel.setWidget(6, QFormLayout.ItemRole.FieldRole, self.containerARange)

        self.labelBRange = QLabel(self.groupModel)
        self.labelBRange.setObjectName("labelBRange")

        self.layoutModel.setWidget(7, QFormLayout.ItemRole.LabelRole, self.labelBRange)

        self.containerBRange = QWidget(self.groupModel)
        self.containerBRange.setObjectName("containerBRange")
        self.layoutContainerBRange = QHBoxLayout(self.containerBRange)
        self.layoutContainerBRange.setObjectName("layoutContainerBRange")
        self.layoutContainerBRange.setContentsMargins(0, 0, 0, 0)
        self.spinBMin = QDoubleSpinBox(self.containerBRange)
        self.spinBMin.setObjectName("spinBMin")
        self.spinBMin.setMinimum(0.000000000000000)
        self.spinBMin.setMaximum(0.500000000000000)
        self.spinBMin.setValue(0.000000000000000)
        self.spinBMin.setDecimals(4)
        self.spinBMin.setSingleStep(0.001000000000000)

        self.layoutContainerBRange.addWidget(self.spinBMin)

        self.spinBMax = QDoubleSpinBox(self.containerBRange)
        self.spinBMax.setObjectName("spinBMax")
        self.spinBMax.setMinimum(0.000000000000000)
        self.spinBMax.setMaximum(0.500000000000000)
        self.spinBMax.setValue(0.020000000000000)
        self.spinBMax.setDecimals(4)
        self.spinBMax.setSingleStep(0.001000000000000)

        self.layoutContainerBRange.addWidget(self.spinBMax)

        self.layoutModel.setWidget(7, QFormLayout.ItemRole.FieldRole, self.containerBRange)

        self.buttonFitModel = QPushButton(self.groupModel)
        self.buttonFitModel.setObjectName("buttonFitModel")

        self.layoutModel.setWidget(8, QFormLayout.ItemRole.SpanningRole, self.buttonFitModel)

        self.labelThickness = QLabel(self.groupModel)
        self.labelThickness.setObjectName("labelThickness")

        self.layoutModel.setWidget(9, QFormLayout.ItemRole.LabelRole, self.labelThickness)

        self.valueThickness = QLabel(self.groupModel)
        self.valueThickness.setObjectName("valueThickness")

        self.layoutModel.setWidget(9, QFormLayout.ItemRole.FieldRole, self.valueThickness)

        self.labelCauchyA = QLabel(self.groupModel)
        self.labelCauchyA.setObjectName("labelCauchyA")

        self.layoutModel.setWidget(10, QFormLayout.ItemRole.LabelRole, self.labelCauchyA)

        self.valueCauchyA = QLabel(self.groupModel)
        self.valueCauchyA.setObjectName("valueCauchyA")

        self.layoutModel.setWidget(10, QFormLayout.ItemRole.FieldRole, self.valueCauchyA)

        self.labelCauchyB = QLabel(self.groupModel)
        self.labelCauchyB.setObjectName("labelCauchyB")

        self.layoutModel.setWidget(11, QFormLayout.ItemRole.LabelRole, self.labelCauchyB)

        self.valueCauchyB = QLabel(self.groupModel)
        self.valueCauchyB.setObjectName("valueCauchyB")

        self.layoutModel.setWidget(11, QFormLayout.ItemRole.FieldRole, self.valueCauchyB)

        self.labelMse = QLabel(self.groupModel)
        self.labelMse.setObjectName("labelMse")

        self.layoutModel.setWidget(12, QFormLayout.ItemRole.LabelRole, self.labelMse)

        self.valueMse = QLabel(self.groupModel)
        self.valueMse.setObjectName("valueMse")

        self.layoutModel.setWidget(12, QFormLayout.ItemRole.FieldRole, self.valueMse)

        self.layoutSide.addWidget(self.groupModel)

        self.spacerSide = QSpacerItem(
            20, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding
        )

        self.layoutSide.addItem(self.spacerSide)

        self.scrollSide.setWidget(self.contentSide)

        self.layoutMain.addWidget(self.scrollSide, 0, 1, 2, 1)

        self.layoutMain.setRowStretch(0, 3)
        self.layoutMain.setRowStretch(1, 1)
        self.layoutMain.setColumnStretch(0, 2)

        self.retranslateUi(SpectralEllipsometryTab)

        self.tabPlots.setCurrentIndex(0)

        QMetaObject.connectSlotsByName(SpectralEllipsometryTab)

    # setupUi

    def retranslateUi(self, SpectralEllipsometryTab):
        self.tabPlots.setTabText(
            self.tabPlots.indexOf(self.tabPageSpectrum),
            QCoreApplication.translate("SpectralEllipsometryTab", "Spektrum", None),
        )
        self.tabPlots.setTabText(
            self.tabPlots.indexOf(self.tabPagePsiDelta),
            QCoreApplication.translate("SpectralEllipsometryTab", "\u03a8 / \u0394", None),
        )
        self.tabPlots.setTabText(
            self.tabPlots.indexOf(self.tabPageNk),
            QCoreApplication.translate("SpectralEllipsometryTab", "n / k", None),
        )
        # if QT_CONFIG(tooltip)
        self.tableScans.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Abgeschlossene Analysator-Scans (eine Zeile je Einfallswinkel). Auswahl zeigt den Scan in den Spektren.",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.groupSpectrometer.setTitle(
            QCoreApplication.translate("SpectralEllipsometryTab", "Spektrometer", None)
        )
        # if QT_CONFIG(tooltip)
        self.comboDevice.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab", "Gefundene Avantes-Spektrometer (Seriennummer)", None
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.buttonRefreshDevices.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Suchen", None)
        )
        # if QT_CONFIG(tooltip)
        self.buttonRefreshDevices.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab", "Nach angeschlossenen Spektrometern suchen", None
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.buttonConnect.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Verbinden", None)
        )
        self.buttonDisconnect.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Trennen", None)
        )
        self.labelDeviceInfo.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Ger\u00e4t:", None)
        )
        self.valueDeviceInfo.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None)
        )
        self.groupAcquisition.setTitle(
            QCoreApplication.translate("SpectralEllipsometryTab", "Aufnahme", None)
        )
        self.labelIntegration.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Integrationszeit:", None)
        )
        self.spinIntegration.setSuffix(
            QCoreApplication.translate("SpectralEllipsometryTab", " ms", None)
        )
        # if QT_CONFIG(tooltip)
        self.spinIntegration.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab", "Integrationszeit pro Einzelscan", None
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.labelAverages.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Mittelungen:", None)
        )
        # if QT_CONFIG(tooltip)
        self.spinAverages.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab", "Anzahl Einzelscans, die das Spektrometer mittelt", None
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.labelPeak.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Maximum:", None)
        )
        self.valuePeak.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None)
        )
        self.checkAutoAtAnalyser.setText(
            QCoreApplication.translate(
                "SpectralEllipsometryTab", "Bei hellster Analysatorstellung", None
            )
        )
        # if QT_CONFIG(tooltip)
        self.checkAutoAtAnalyser.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Vor der Suche den Analysator auf die hellste Stellung fahren, damit der Scan nirgends \u00fcbersteuert",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.buttonAutoIntegration.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Auto-Integration", None)
        )
        # if QT_CONFIG(tooltip)
        self.buttonAutoIntegration.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Integrationszeit so einstellen, dass das Maximum im Auswertebereich den Zielpegel erreicht",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.checkLive.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Live-Spektrum", None)
        )
        # if QT_CONFIG(tooltip)
        self.checkLive.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab", "Spektren fortlaufend aufnehmen und anzeigen", None
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.groupDark.setTitle(
            QCoreApplication.translate("SpectralEllipsometryTab", "Dunkelspektrum", None)
        )
        self.labelLightPort.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Lichtschalter:", None)
        )
        # if QT_CONFIG(tooltip)
        self.comboLightPort.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Digitalausgang des Spektrometers, der die LED (oder einen Shutter) schaltet. Ohne Ausgang wird das Dunkelspektrum von Hand aufgenommen.",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.checkLightOffHigh.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Licht aus bei High-Pegel", None)
        )
        # if QT_CONFIG(tooltip)
        self.checkLightOffHigh.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Angehakt: High am Ausgang schaltet das Licht aus; sonst Low",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.checkAutoDark.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Automatisch erneuern", None)
        )
        # if QT_CONFIG(tooltip)
        self.checkAutoDark.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Dunkelspektrum im Intervall und nach jeder \u00c4nderung der Aufnahme automatisch neu aufnehmen (braucht den Lichtschalter)",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.labelAutoDarkInterval.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Intervall:", None)
        )
        self.spinAutoDarkInterval.setSuffix(
            QCoreApplication.translate("SpectralEllipsometryTab", " min", None)
        )
        self.labelDarkStatus.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Status:", None)
        )
        self.valueDarkStatus.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None)
        )
        self.buttonTakeDark.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Dunkelspektrum aufnehmen", None)
        )
        self.groupGeometry.setTitle(
            QCoreApplication.translate("SpectralEllipsometryTab", "Geometrie", None)
        )
        self.labelPolariser.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Polarisator P:", None)
        )
        self.spinPolariser.setSuffix(
            QCoreApplication.translate("SpectralEllipsometryTab", " \u00b0", None)
        )
        # if QT_CONFIG(tooltip)
        self.spinPolariser.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Fester Polarisator-Azimut relativ zur Einfallsebene (nicht 0\u00b0 oder 90\u00b0)",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.labelAnalyserOffset.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Analysator-Offset:", None)
        )
        self.spinAnalyserOffset.setSuffix(
            QCoreApplication.translate("SpectralEllipsometryTab", " \u00b0", None)
        )
        # if QT_CONFIG(tooltip)
        self.spinAnalyserOffset.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Analysator-Azimut bei KDC101-Stellung 0 (Standard: P + 90\u00b0, gekreuzt im Geradeausstrahl)",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.labelAmbientIndex.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "n Umgebung:", None)
        )
        self.labelAoi.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Einfallswinkel:", None)
        )
        self.spinAoi.setSuffix(
            QCoreApplication.translate("SpectralEllipsometryTab", " \u00b0", None)
        )
        self.checkAoiFromEncoder.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Vom Probenencoder", None)
        )
        # if QT_CONFIG(tooltip)
        self.checkAoiFromEncoder.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Einfallswinkel aus dem Probenwinkel relativ zum AOI-Nullpunkt \u00fcbernehmen",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.labelLiveAoi.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "AOI live:", None)
        )
        self.valueLiveAoi.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None)
        )
        self.buttonSetAoiZero.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "AOI-Nullpunkt setzen", None)
        )
        # if QT_CONFIG(tooltip)
        self.buttonSetAoiZero.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Aktuellen Probenwinkel als senkrechten Einfall (0\u00b0) \u00fcbernehmen",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.labelKdcPosition.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Analysator:", None)
        )
        self.valueKdcPosition.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None)
        )
        self.groupScan.setTitle(
            QCoreApplication.translate("SpectralEllipsometryTab", "Analysator-Scan", None)
        )
        self.labelScanStart.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Start:", None)
        )
        self.spinScanStart.setSuffix(
            QCoreApplication.translate("SpectralEllipsometryTab", " \u00b0", None)
        )
        self.labelScanEnd.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Ende:", None)
        )
        self.spinScanEnd.setSuffix(
            QCoreApplication.translate("SpectralEllipsometryTab", " \u00b0", None)
        )
        self.labelScanStep.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Schritt:", None)
        )
        self.spinScanStep.setSuffix(
            QCoreApplication.translate("SpectralEllipsometryTab", " \u00b0", None)
        )
        self.labelSettleMs.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Wartezeit:", None)
        )
        self.spinSettleMs.setSuffix(
            QCoreApplication.translate("SpectralEllipsometryTab", " ms", None)
        )
        # if QT_CONFIG(tooltip)
        self.spinSettleMs.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Wartezeit nach jeder Analysatorbewegung vor der Aufnahme",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.labelScanProgress.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Fortschritt:", None)
        )
        self.valueScanProgress.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None)
        )
        self.buttonStartScan.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Scan starten", None)
        )
        self.buttonAbortScan.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Abbrechen", None)
        )
        self.groupEvaluation.setTitle(
            QCoreApplication.translate("SpectralEllipsometryTab", "Auswertung", None)
        )
        self.labelBand.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Bereich (nm):", None)
        )
        # if QT_CONFIG(tooltip)
        self.spinBandMin.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Untere Grenze des Auswertebereichs (auch f\u00fcr die Auto-Integration)",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        # if QT_CONFIG(tooltip)
        self.spinBandMax.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab", "Obere Grenze des Auswertebereichs", None
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.labelBinning.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Binning:", None)
        )
        self.spinBinning.setSuffix(
            QCoreApplication.translate("SpectralEllipsometryTab", " px", None)
        )
        # if QT_CONFIG(tooltip)
        self.spinBinning.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Benachbarte Pixel mitteln (weniger Rauschen, geringere Aufl\u00f6sung)",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.labelModulation.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Modulation:", None)
        )
        self.valueModulation.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None)
        )
        self.buttonDeleteSelected.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Auswahl l\u00f6schen", None)
        )
        self.buttonDeleteLast.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Letzten l\u00f6schen", None)
        )
        self.buttonClear.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Alle l\u00f6schen", None)
        )
        self.groupModel.setTitle(
            QCoreApplication.translate("SpectralEllipsometryTab", "Schichtmodell (Cauchy)", None)
        )
        self.labelSubstrate.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Substrat:", None)
        )
        self.labelSubstrateN.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "n Substrat:", None)
        )
        self.labelSubstrateK.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "k Substrat:", None)
        )
        self.buttonLoadSubstrate.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Materialdatei laden\u2026", None)
        )
        # if QT_CONFIG(tooltip)
        self.buttonLoadSubstrate.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Textdatei mit Zeilen \u201eWellenl\u00e4nge (nm), n, k\u201c",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.valueSubstrateFile.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None)
        )
        self.labelDRange.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Dicke (nm):", None)
        )
        self.labelARange.setText(QCoreApplication.translate("SpectralEllipsometryTab", "A:", None))
        self.labelBRange.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "B (\u00b5m\u00b2):", None)
        )
        self.buttonFitModel.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Modell fitten", None)
        )
        # if QT_CONFIG(tooltip)
        self.buttonFitModel.setToolTip(
            QCoreApplication.translate(
                "SpectralEllipsometryTab",
                "Dicke und Cauchy-Parameter einer transparenten Schicht an alle Scans fitten",
                None,
            )
        )
        # endif // QT_CONFIG(tooltip)
        self.labelThickness.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "Dicke:", None)
        )
        self.valueThickness.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None)
        )
        self.labelCauchyA.setText(QCoreApplication.translate("SpectralEllipsometryTab", "A:", None))
        self.valueCauchyA.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None)
        )
        self.labelCauchyB.setText(QCoreApplication.translate("SpectralEllipsometryTab", "B:", None))
        self.valueCauchyB.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None)
        )
        self.labelMse.setText(
            QCoreApplication.translate("SpectralEllipsometryTab", "RMS-Abweichung:", None)
        )
        self.valueMse.setText(QCoreApplication.translate("SpectralEllipsometryTab", "\u2014", None))
        pass

    # retranslateUi
