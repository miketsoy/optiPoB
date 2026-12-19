"""Dark theme for the standalone prototype window."""

COLORS = {
    "bg": "#0b0f16",
    "card": "#131a25",
    "card_border": "#263244",
    "text": "#e6edf7",
    "muted": "#92a2b8",
    "accent": "#4ea8ff",
    "accent_soft": "#163657",
    "positive": "#3ddc97",
    "negative": "#ff7889",
    "warn": "#ffbf69",
    "pink": "#ff78b7",
    "grid": "#293548",
}

STYLE_SHEET = """
QWidget {
    color: #e6edf7;
    font-family: "Segoe UI";
    font-size: 13px;
}
QMainWindow, QWidget#centralRoot {
    background: #0b0f16;
}
QFrame#headerBar {
    background: #101722;
    border-bottom: 1px solid #263244;
}
QLabel#appTitle {
    font-size: 22px;
    font-weight: 700;
    color: #f4f8ff;
}
QLabel#appSubtitle, QLabel#mutedLabel, QLabel#hoverLabel {
    color: #92a2b8;
    font-size: 12px;
}
QLabel#demoBadge {
    color: #ffbf69;
    background: #2c2415;
    border: 1px solid #66502b;
    border-radius: 13px;
    padding: 5px 12px;
    font-weight: 600;
}
QFrame#plotCard, QFrame#sideCard, QFrame#metricCard {
    background: #131a25;
    border: 1px solid #263244;
    border-radius: 12px;
}
QLabel#sectionLabel {
    color: #92a2b8;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1px;
}
QLabel#pointIndex {
    color: #4ea8ff;
    font-size: 12px;
    font-weight: 700;
}
QLabel#pointTitle {
    font-size: 17px;
    font-weight: 600;
    color: #f4f8ff;
}
QLabel#flagsLabel {
    color: #ffbf69;
    font-weight: 600;
}
QLabel#metricTitle {
    color: #92a2b8;
    font-size: 11px;
    font-weight: 600;
}
QLabel#metricValue {
    font-size: 24px;
    font-weight: 700;
    color: #f4f8ff;
}
QLabel#attrsLabel {
    font-size: 13px;
    color: #d4deec;
}
QLabel#nodeInfo {
    color: #92a2b8;
    font-size: 12px;
}
QLabel#legendLabel {
    color: #9eafc5;
    font-size: 12px;
}
QLabel#bannerLabel {
    color: #9ce7c2;
    background: #102a22;
    border: 1px solid #24654c;
    border-radius: 8px;
    padding: 9px 11px;
}
QPushButton {
    background: #172131;
    color: #dce8f8;
    border: 1px solid #314158;
    border-radius: 8px;
    padding: 7px 12px;
    font-weight: 600;
}
QPushButton:hover {
    background: #203047;
    border-color: #4e6f96;
}
QPushButton:pressed {
    background: #111a28;
}
QPushButton:disabled {
    color: #66768a;
    background: #111823;
    border-color: #202b3a;
}
QPushButton#primaryButton {
    background: #2276c9;
    border: 1px solid #55a7f5;
    color: #ffffff;
    padding: 11px 14px;
    font-size: 14px;
}
QPushButton#primaryButton:hover {
    background: #2c86dc;
}
QPushButton#primaryButton:disabled {
    background: #142b43;
    border-color: #234361;
    color: #7e9ab5;
}
QSplitter::handle {
    background: transparent;
    width: 12px;
}
QStatusBar {
    background: #0e141e;
    border-top: 1px solid #263244;
    color: #92a2b8;
    font-size: 12px;
}
QStatusBar::item { border: 0; }
"""
