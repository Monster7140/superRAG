#include <QApplication>
#include <QFile>
#include <QIcon>
#include <QtPlugin>

#include "mainwindow.h"

#ifdef QT_STATIC
Q_IMPORT_PLUGIN(QWindowsIntegrationPlugin)
#endif

int main(int argc, char **argv) {
    QCoreApplication::setAttribute(Qt::AA_EnableHighDpiScaling);
    QApplication app(argc, argv);
    app.setOrganizationName("SuperRAG");
    app.setApplicationName("SuperRAG");
    app.setApplicationVersion(APP_VERSION);
    app.setStyle("Fusion");
    app.setWindowIcon(QIcon(":/icon.png"));
    QFile f(":/style.qss");
    f.open(QIODevice::ReadOnly);
    app.setStyleSheet(QString::fromUtf8(f.readAll()));
    MainWindow w;
    static_cast<QWidget &>(w).show();
    return app.exec();
}
