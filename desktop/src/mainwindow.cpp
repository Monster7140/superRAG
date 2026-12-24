#include "mainwindow.h"

#include <QApplication>
#include <QCloseEvent>
#include <QDesktopServices>
#include <QHBoxLayout>
#include <QMessageBox>
#include <QPushButton>
#include <QSettings>
#include <QVBoxLayout>

#include "askpage.h"
#include "datapage.h"
#include "modelspage.h"
#include "settingspage.h"
#include "tunepage.h"
#include "ui.h"

MainWindow::MainWindow() {
    setWindowTitle("SuperRAG");
    resize(1280, 820);
    setMinimumSize(900, 560);
    QSettings s;
    restoreGeometry(s.value("geometry").toByteArray());

    m_root = new QStackedWidget;
    setCentralWidget(m_root);

    QWidget *waiting = new QWidget;
    QVBoxLayout *w = new QVBoxLayout(waiting);
    m_wait = ui::soft(tr("Starting SuperRAG"));
    m_wait->setAlignment(Qt::AlignCenter);
    m_wait->setTextInteractionFlags(Qt::TextSelectableByMouse);
    w->addStretch();
    w->addWidget(m_wait);
    w->addStretch();
    m_root->addWidget(waiting);

    QWidget *body = new QWidget;
    QHBoxLayout *h = new QHBoxLayout(body);
    h->setContentsMargins(0, 0, 0, 0);
    h->setSpacing(0);
    QFrame *nav = new QFrame;
    nav->setObjectName("nav");
    nav->setFixedWidth(196);
    QVBoxLayout *n = new QVBoxLayout(nav);
    n->setContentsMargins(10, 16, 10, 14);
    n->setSpacing(3);
    QLabel *brand = new QLabel("SuperRAG");
    brand->setObjectName("brand");
    brand->setContentsMargins(10, 0, 0, 12);
    n->addWidget(brand);
    m_nav = new QButtonGroup(this);
    const QStringList names = {tr("Ask"), tr("Data"), tr("Fine-tune"), tr("Models"), tr("Settings")};
    for (int i = 0; i < names.size(); ++i) {
        QPushButton *b = new QPushButton(names[i]);
        b->setCheckable(true);
        b->setShortcut(QKeySequence(QString("Ctrl+%1").arg(i + 1)));
        m_nav->addButton(b, i);
        n->addWidget(b);
    }
    connect(m_nav, static_cast<void (QButtonGroup::*)(int)>(&QButtonGroup::buttonClicked), this, &MainWindow::show);
    n->addStretch();
    m_work = ui::soft();
    m_gpuText = ui::soft();
    m_ramText = ui::soft();
    m_gpu = new QProgressBar;
    m_ram = new QProgressBar;
    for (QProgressBar *p : {m_gpu, m_ram}) p->setTextVisible(false);
    n->addWidget(m_work);
    n->addWidget(m_gpuText);
    n->addWidget(m_gpu);
    n->addWidget(m_ramText);
    n->addWidget(m_ram);
    h->addWidget(nav);

    m_stack = new QStackedWidget;
    h->addWidget(m_stack, 1);
    m_root->addWidget(body);

    m_toast = new QLabel(this);
    m_toast->setStyleSheet("background:#1b2421;color:#ffffff;border-radius:7px;padding:10px 16px;");
    m_toast->setWordWrap(true);
    m_toast->setTextFormat(Qt::PlainText);
    m_toast->hide();
    m_toastTimer.setSingleShot(true);
    connect(&m_toastTimer, &QTimer::timeout, m_toast, &QLabel::hide);
    connect(&m_api, &Api::failed, this, &MainWindow::say);

    connect(&m_backend, &Backend::failed, this, [this](const QString &t) { m_wait->setText(t); });
    connect(&m_backend, &Backend::ready, this, [this]() {
        m_api.setBase(m_backend.url());
        for (Page *p : {static_cast<Page *>(new AskPage(&m_api)), static_cast<Page *>(new DataPage(&m_api)), static_cast<Page *>(new TunePage(&m_api)),
                        static_cast<Page *>(new ModelsPage(&m_api)), static_cast<Page *>(new SettingsPage(&m_api))}) {
            m_stack->addWidget(p);
            connect(p, &Page::go, this, &MainWindow::show);
            connect(p, &Page::say, this, &MainWindow::say);
        }
        m_ready = true;
        m_root->setCurrentIndex(1);
        show(qEnvironmentVariableIntValue("SUPERRAG_PAGE"));
        refresh();
        m_tick.start(1500);
    });
    connect(&m_tick, &QTimer::timeout, this, &MainWindow::refresh);
    m_backend.start();
}

void MainWindow::show(int page) {
    if (!m_ready) return;
    if (page != m_stack->currentIndex() && current() && !current()->canLeave()) {
        m_nav->button(m_stack->currentIndex())->setChecked(true);
        return;
    }
    m_nav->button(page)->setChecked(true);
    m_stack->setCurrentIndex(page);
    current()->opened();
}

void MainWindow::refresh() {
    if (isMinimized()) return;
    current()->tick();
    m_api.get("/status", this, [this](const QJsonValue &v) {
        const QJsonObject o = v.toObject(), hw = o["hardware"].toObject(), gpu = hw["gpu"].toObject(), counts = o["counts"].toObject(), job = o["job"].toObject();
        QStringList work;
        if (!job.isEmpty()) work << job["stage"].toString() + " " + ui::percent(job["progress"].toDouble());
        if (counts["waiting"].toInt()) work << tr("Indexing %1").arg(ui::count(counts["waiting"].toInt(), "file"));
        m_work->setText(work.join('\n'));
        m_work->setVisible(!work.isEmpty());
        const bool has = !gpu.isEmpty();
        m_gpu->setVisible(has);
        m_gpuText->setVisible(has);
        auto meter = [](QLabel *l, QProgressBar *p, const QString &name, double used, double total) {
            l->setText(QString("%1 %2 of %3").arg(name, ui::gb(used), ui::gb(total)));
            p->setMaximum(qMax(1, int(total)));
            p->setValue(int(used));
        };
        if (has) meter(m_gpuText, m_gpu, "GPU", gpu["used_mb"].toDouble(), gpu["vram_mb"].toDouble());
        meter(m_ramText, m_ram, "Memory", hw["ram_used_mb"].toDouble(), hw["ram_mb"].toDouble());
        for (int i = 0; i < m_stack->count(); ++i) static_cast<Page *>(m_stack->widget(i))->status(o);
    }, [this](const QString &t) {
        m_work->setText(t);
        m_work->show();
    });
}

void MainWindow::say(const QString &text) {
    m_toast->setText(text);
    m_toast->show();
    m_toast->raise();
    placeToast();
    m_toastTimer.start(qMax(3500, text.size() * 60));
}

void MainWindow::placeToast() {
    const int w = qMin(620, width() - 80);
    const int need = qMin(w, m_toast->fontMetrics().width(m_toast->text()) + 48);
    m_toast->setFixedWidth(qMax(160, need));
    m_toast->adjustSize();
    m_toast->resize(m_toast->width(), m_toast->heightForWidth(m_toast->width()));
    m_toast->move((width() - m_toast->width()) / 2, height() - m_toast->height() - 26);
}

void MainWindow::resizeEvent(QResizeEvent *e) {
    QMainWindow::resizeEvent(e);
    if (m_toast->isVisible()) placeToast();
}

void MainWindow::closeEvent(QCloseEvent *e) {
    if (m_ready && !current()->canLeave()) {
        e->ignore();
        return;
    }
    if (m_work->isVisible() && !m_work->text().isEmpty() && m_ready &&
        QMessageBox::question(this, tr("Close SuperRAG"), tr("Work is still running:\n%1\n\nIndexing continues at the next start. Fine-tuning would be lost. Close anyway?").arg(m_work->text())) != QMessageBox::Yes) {
        e->ignore();
        return;
    }
    QSettings().setValue("geometry", saveGeometry());
    m_tick.stop();
    hide();
    m_backend.stop();
    e->accept();
}
