# Desktop app. Built and tested with Qt 5.7.1 and MinGW (32 bit); newer Qt 5 versions work too.
QT += core gui widgets network
TEMPLATE = app
TARGET = SuperRAG
CONFIG += c++11 release
VERSION = 1.0.0
DEFINES += QT_DEPRECATED_WARNINGS APP_VERSION=\\\"$$VERSION\\\"
SOURCES += src/main.cpp src/api.cpp src/backend.cpp src/ui.cpp src/mainwindow.cpp src/askpage.cpp src/datapage.cpp src/tunepage.cpp src/modelspage.cpp src/settingspage.cpp
HEADERS += src/api.h src/backend.h src/ui.h src/mainwindow.h src/askpage.h src/datapage.h src/tunepage.h src/modelspage.h src/settingspage.h
RESOURCES += resources.qrc
win32: RC_ICONS = icon.ico
# With a static Qt the compiler runtime goes in too, and SuperRAG.exe needs no DLL files.
win32-g++:contains(QT_CONFIG, static): QMAKE_LFLAGS += -static -static-libgcc -static-libstdc++
