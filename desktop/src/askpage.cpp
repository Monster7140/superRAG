#include "askpage.h"

#include <QApplication>
#include <QClipboard>
#include <QDesktopServices>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFontMetrics>
#include <QKeyEvent>
#include <QMenu>
#include <QRegularExpression>
#include <QScrollArea>
#include <QScrollBar>
#include <QUuid>

#include "ui.h"

static QString fileTitle(const QJsonArray &files) {
    return files.first().toObject()["cited"].toBool() ? QObject::tr("Source files") : QObject::tr("Files searched");
}
static QString filePlaces(const QJsonObject &file) {
    QStringList all;
    for (const QJsonValue &p : file["places"].toArray()) all << p.toString();
    const QString s = QStringList(all.mid(0, 4)).join("; ");
    return all.size() > 4 ? s + QObject::tr(" and %1 more").arg(all.size() - 4) : s;
}

AnswerView::AnswerView(QWidget *parent) : QTextBrowser(parent) {
    setOpenLinks(false);
    setVerticalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    setHorizontalScrollBarPolicy(Qt::ScrollBarAsNeeded);
    setFrameShape(QFrame::NoFrame);
    document()->setDocumentMargin(0);
    document()->setDefaultStyleSheet("a{color:#0f5c4c;} p{margin:0 0 8px 0;} li{margin-bottom:3px;}");
}
void AnswerView::setMarkdown(const QString &text) {
    setContent(ui::markdown(text));
}
void AnswerView::setContent(const QString &html) {
    setHtml(html);
    fit();
}
void AnswerView::fit() {
    document()->setTextWidth(viewport()->width());
    const int extra = document()->idealWidth() > viewport()->width() + 1 ? 16 : 0;  // room for a sideways scroll bar
    setFixedHeight(int(document()->size().height()) + 4 + extra);
}
void AnswerView::resizeEvent(QResizeEvent *e) {
    QTextBrowser::resizeEvent(e);
    fit();
}

AskPage::AskPage(Api *api) : Page(api) {
    QHBoxLayout *h = new QHBoxLayout(this);
    h->setContentsMargins(0, 0, 0, 0);
    h->setSpacing(0);

    QFrame *left = new QFrame;
    left->setObjectName("chatlist");
    left->setFixedWidth(210);
    QVBoxLayout *l = new QVBoxLayout(left);
    l->setContentsMargins(10, 14, 10, 10);
    QPushButton *fresh = ui::button(tr("New chat"));
    connect(fresh, &QPushButton::clicked, this, &AskPage::newChat);
    m_chats = new QListWidget;
    m_chats->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    m_chats->setTextElideMode(Qt::ElideRight);
    m_chats->setContextMenuPolicy(Qt::CustomContextMenu);
    connect(m_chats, &QListWidget::itemClicked, this, [this](QListWidgetItem *i) { openChat(i->data(Qt::UserRole).toInt()); });
    auto remove = [this](QListWidgetItem *i) {
        if (!i || m_live) return;
        const int id = i->data(Qt::UserRole).toInt();
        m_api->send("DELETE", QString("/chats/%1").arg(id), QJsonObject(), this, [this, id](const QJsonValue &) {
            if (id == m_chat) newChat(); else loadChats();
        });
    };
    connect(m_chats, &QListWidget::customContextMenuRequested, this, [this, remove](const QPoint &p) {
        QListWidgetItem *i = m_chats->itemAt(p);
        if (!i) return;
        QMenu menu;
        menu.addAction(tr("Delete chat"));
        if (menu.exec(m_chats->viewport()->mapToGlobal(p))) remove(i);
    });
    l->addWidget(fresh);
    l->addWidget(m_chats, 1);
    h->addWidget(left);

    QVBoxLayout *mid = new QVBoxLayout;
    mid->setContentsMargins(0, 0, 0, 16);
    QWidget *inner = new QWidget;
    QHBoxLayout *center = new QHBoxLayout(inner);
    center->setContentsMargins(26, 22, 26, 10);
    QWidget *column = new QWidget;
    column->setMaximumWidth(780);
    m_log = new QVBoxLayout(column);
    m_log->setContentsMargins(0, 0, 0, 0);
    m_log->setSpacing(12);
    m_log->addStretch();
    center->addWidget(column, 1);
    m_scroll = static_cast<QScrollArea *>(ui::scroll(inner));
    mid->addWidget(m_scroll, 1);

    QFrame *box = new QFrame;
    box->setObjectName("composer");
    QVBoxLayout *b = new QVBoxLayout(box);
    b->setContentsMargins(10, 8, 10, 8);
    m_input = new QPlainTextEdit;
    m_input->setPlaceholderText(tr("Ask about your documents"));
    m_input->setFixedHeight(56);
    m_input->setTabChangesFocus(true);
    m_input->installEventFilter(this);
    b->addWidget(m_input);
    QHBoxLayout *br = new QHBoxLayout;
    m_set = new QComboBox;
    m_set->setMinimumWidth(170);
    m_send = ui::button(tr("Ask"), "main");
    connect(m_send, &QPushButton::clicked, this, [this]() { m_live ? stop() : send(); });
    br->addWidget(m_set);
    br->addStretch();
    br->addWidget(m_send);
    b->addLayout(br);
    QHBoxLayout *bc = new QHBoxLayout;
    bc->setContentsMargins(26, 0, 26, 0);
    box->setMaximumWidth(780);
    bc->addWidget(box, 1);
    mid->addLayout(bc);
    h->addLayout(mid, 1);

    m_sources = new QFrame;
    m_sources->setObjectName("sidepanel");
    m_sources->setFixedWidth(330);
    QVBoxLayout *s = new QVBoxLayout(m_sources);
    s->setContentsMargins(14, 14, 6, 6);
    QHBoxLayout *sh = new QHBoxLayout;
    sh->addWidget(ui::heading(tr("Sources")), 1);
    QPushButton *close = ui::button(tr("Close"), "link");
    connect(close, &QPushButton::clicked, m_sources, &QWidget::hide);
    sh->addWidget(close);
    s->addLayout(sh);
    QWidget *list = new QWidget;
    m_sourceList = new QVBoxLayout(list);
    m_sourceList->setContentsMargins(0, 0, 8, 0);
    m_sourceList->addStretch();
    m_sourceScroll = static_cast<QScrollArea *>(ui::scroll(list));
    m_sourceScroll->setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: #ffffff; }");
    s->addWidget(m_sourceScroll, 1);
    m_sources->hide();
    h->addWidget(m_sources);

    m_paint.setSingleShot(true);
    m_paint.setInterval(80);
    connect(&m_paint, &QTimer::timeout, this, [this]() {
        if (!m_live) return;
        const bool end = m_scroll->verticalScrollBar()->maximum() - m_scroll->verticalScrollBar()->value() < 90;
        m_live->view->setVisible(!m_live->text.isEmpty());
        m_live->view->setMarkdown(m_live->text);
        if (end) toBottom();
    });
    showEmpty();
}

bool AskPage::eventFilter(QObject *o, QEvent *e) {
    if (o == m_input && e->type() == QEvent::KeyPress) {
        QKeyEvent *k = static_cast<QKeyEvent *>(e);
        if ((k->key() == Qt::Key_Return || k->key() == Qt::Key_Enter) && !(k->modifiers() & Qt::ShiftModifier)) {
            if (!m_live) send();
            return true;
        }
    }
    return Page::eventFilter(o, e);
}

void AskPage::opened() {
    loadChats();
    m_api->get("/collections", this, [this](const QJsonValue &v) {
        const QVariant keep = m_set->currentData();
        m_set->clear();
        m_set->addItem(tr("All datasets"), 0);
        for (const QJsonValue &c : v.toArray()) m_set->addItem(c.toObject()["name"].toString(), c.toObject()["id"].toInt());
        m_set->setCurrentIndex(qMax(0, m_set->findData(keep)));
    });
    m_input->setFocus();
}

void AskPage::status(const QJsonObject &s) {
    const bool first = m_status.isEmpty() || m_status["counts"] != s["counts"] || m_status["ready"] != s["ready"];
    m_status = s;
    if (first && m_empty) showEmpty();
}

void AskPage::loadChats() {
    m_api->get("/chats", this, [this](const QJsonValue &v) {
        m_chats->clear();
        for (const QJsonValue &c : v.toArray()) {
            const QJsonObject o = c.toObject();
            QListWidgetItem *i = new QListWidgetItem(o["title"].toString().simplified(), m_chats);
            i->setData(Qt::UserRole, o["id"].toInt());
            i->setToolTip(o["title"].toString());
            if (o["id"].toInt() == m_chat) m_chats->setCurrentItem(i);
        }
    });
}

void AskPage::showEmpty() {
    if (!m_empty) {
        m_empty = new QLabel;
        m_empty->setWordWrap(true);
        m_empty->setTextFormat(Qt::RichText);
        connect(m_empty, &QLabel::linkActivated, this, [this](const QString &l) { emit go(l == "data" ? MainWindow::Data : MainWindow::Models); });
        m_log->insertWidget(0, m_empty);
    }
    const int ready = m_status["counts"].toObject()["ready"].toInt();
    QString t = "<p style=\"margin-top:110px;font-size:19pt;font-weight:600\">" + tr("What do you want to know?") + "</p><p style=\"color:#5b6763\">";
    t += ready ? tr("Answers come only from your %1, with the source of each statement.").arg(ui::count(ready, "document"))
               : tr("Answers come only from the documents that you add, with the source of each statement.");
    t += "</p>";
    if (!m_status.isEmpty() && !m_status["ready"].toBool()) t += "<p>" + tr("A model is missing.") + " <a style=\"color:#0f5c4c\" href=\"models\">" + tr("See which one on the Models page") + "</a></p>";
    if (!m_status.isEmpty() && !ready) t += "<p><a style=\"color:#0f5c4c\" href=\"data\">" + tr("Add your first files") + "</a></p>";
    m_empty->setText(t);
}

void AskPage::newChat() {
    if (m_live) return;
    m_chat = 0;
    qDeleteAll(m_answers);
    m_answers.clear();
    while (m_log->count() > 1) {
        QLayoutItem *i = m_log->takeAt(0);
        if (i->widget()) i->widget()->deleteLater();
        delete i;
    }
    m_empty = nullptr;
    m_sources->hide();
    showEmpty();
    loadChats();
    m_input->setFocus();
}

void AskPage::openChat(int id) {
    if (m_live) return;
    m_api->get(QString("/chats/%1").arg(id), this, [this, id](const QJsonValue &v) {
        newChat();
        m_chat = id;
        delete m_empty;
        m_empty = nullptr;
        for (const QJsonValue &x : v.toArray()) {
            const QJsonObject m = x.toObject();
            if (m["role"].toString() == "user") {
                addQuestion(m["text"].toString());
            } else {
                Answer *a = addAnswer();
                a->data = m;
                complete(a);
            }
        }
        if (!m_answers.isEmpty()) showSources(m_answers.last()->data, 0);
        toBottom();
    });
}

void AskPage::addQuestion(const QString &text) {
    QFrame *f = new QFrame;
    f->setObjectName("question");
    QHBoxLayout *h = new QHBoxLayout(f);
    h->setContentsMargins(14, 9, 14, 9);
    QLabel *l = new QLabel(text);
    l->setTextFormat(Qt::PlainText);
    l->setWordWrap(true);
    l->setTextInteractionFlags(Qt::TextSelectableByMouse);
    h->addWidget(l);
    m_log->insertWidget(m_log->count() - 1, f);
}

AskPage::Answer *AskPage::addAnswer() {
    Answer *a = new Answer;
    a->box = new QWidget;
    QVBoxLayout *v = new QVBoxLayout(a->box);
    v->setContentsMargins(2, 0, 0, 14);
    v->setSpacing(6);
    a->view = new AnswerView;
    a->view->hide();
    a->state = ui::soft();
    v->addWidget(a->view);
    v->addWidget(a->state);
    connect(a->view, &QTextBrowser::anchorClicked, this, [this, a](const QUrl &u) {
        if (u.scheme() == "cite") showSources(a->data, u.path().toInt());
    });
    m_log->insertWidget(m_log->count() - 1, a->box);
    m_answers << a;
    return a;
}

void AskPage::complete(Answer *a) {
    a->text = a->data["text"].toString();
    QVBoxLayout *v = static_cast<QVBoxLayout *>(a->box->layout());
    a->state->hide();
    if (a->data["failed"].toBool()) {
        QLabel *l;
        QFrame *n = ui::note(&l, "bad");
        l->setText(a->text);
        v->addWidget(n);
        n->show();
        a->view->hide();
        return;
    }
    a->view->show();
    a->view->setMarkdown(a->text);
    for (const QJsonValue &w : a->data["warnings"].toArray()) {
        QLabel *l;
        QFrame *n = ui::note(&l, "warn");
        l->setText(w.toString());
        v->addWidget(n);
        n->show();
    }
    const QJsonArray files = a->data["files"].toArray();
    if (!files.isEmpty()) {
        QString t = "<b>" + fileTitle(files).toHtmlEscaped() + "</b>";
        for (const QJsonValue &x : files) {
            const QJsonObject f = x.toObject();
            const int page = f["page"].toInt();
            const QString url = m_api->url(QString("/documents/%1/file").arg(f["doc_id"].toInt())).toString() + (page ? QString("#page=%1").arg(page) : QString());
            const QString places = filePlaces(f);
            t += "<br>&bull;&nbsp;<a style=\"color:#0f5c4c\" href=\"" + url.toHtmlEscaped() + "\">" + f["name"].toString().toHtmlEscaped() + "</a>";
            if (!places.isEmpty()) t += " <span style=\"color:#5b6763\">" + places.toHtmlEscaped() + "</span>";
        }
        AnswerView *l = new AnswerView;
        connect(l, &QTextBrowser::anchorClicked, this, [](const QUrl &u) { QDesktopServices::openUrl(u); });
        v->addWidget(l);
        l->setContent(t);
    }
    QHBoxLayout *h = new QHBoxLayout;
    h->setSpacing(2);
    const int sources = a->data["sources"].toArray().size();
    if (sources) {
        QPushButton *b = ui::button(ui::count(sources, "passage"), "link");
        connect(b, &QPushButton::clicked, this, [this, a]() { showSources(a->data, 0); });
        h->addWidget(b);
    }
    QPushButton *copy = ui::button(tr("Copy"), "link");
    connect(copy, &QPushButton::clicked, this, [this, a]() {
        const QJsonArray files = a->data["files"].toArray();
        QString t = a->text;
        if (!files.isEmpty()) t += "\n\n" + fileTitle(files) + ":";
        for (const QJsonValue &x : files) {
            const QString places = filePlaces(x.toObject());
            t += "\n- " + x.toObject()["name"].toString() + (places.isEmpty() ? QString() : " (" + places + ")");
        }
        QApplication::clipboard()->setText(t);
        emit say(tr("Answer copied"));
    });
    h->addWidget(copy);
    if (a->data["found"].toBool() && a->data["id"].toInt()) {
        QPushButton *good = ui::button(tr("Correct"), "link"), *bad = ui::button(tr("Wrong"), "link"), *fix = ui::button(tr("Write a better answer"), "link");
        good->setCheckable(true);
        bad->setCheckable(true);
        good->setChecked(a->data["feedback"].toInt() == 1);
        bad->setChecked(a->data["feedback"].toInt() == -1);
        connect(good, &QPushButton::clicked, this, [=](bool on) { bad->setChecked(false); rate(a, on ? 1 : 0); });
        connect(bad, &QPushButton::clicked, this, [=](bool on) { good->setChecked(false); rate(a, on ? -1 : 0); });
        connect(fix, &QPushButton::clicked, this, [=]() {
            QDialog d(this);
            d.setWindowTitle(tr("Write a better answer"));
            d.resize(560, 320);
            QVBoxLayout *l = new QVBoxLayout(&d);
            l->addWidget(ui::soft(tr("Your version becomes a training example for fine-tuning.")));
            QPlainTextEdit *t = new QPlainTextEdit(QString(a->text).remove(QRegularExpression("\\s*\\[\\d+\\]")));
            l->addWidget(t);
            QDialogButtonBox *bb = new QDialogButtonBox;
            bb->addButton(tr("Save example"), QDialogButtonBox::AcceptRole);
            bb->addButton(tr("Cancel"), QDialogButtonBox::RejectRole);
            connect(bb, &QDialogButtonBox::accepted, &d, &QDialog::accept);
            connect(bb, &QDialogButtonBox::rejected, &d, &QDialog::reject);
            l->addWidget(bb);
            if (d.exec() != QDialog::Accepted || t->toPlainText().trimmed().isEmpty()) return;
            good->setChecked(false);
            bad->setChecked(true);
            rate(a, -1, t->toPlainText());
        });
        h->addWidget(good);
        h->addWidget(bad);
        h->addWidget(fix);
    }
    if (a->data.contains("seconds")) {
        QLabel *t = ui::soft(QString::number(a->data["seconds"].toDouble(), 'f', 1) + " s");
        t->setWordWrap(false);
        h->addWidget(t);
    }
    h->addStretch();
    v->addLayout(h);
    v->addStretch(1);  // spare height goes below the buttons
}

void AskPage::rate(Answer *a, int value, const QString &correction) {
    QJsonObject body;
    body["value"] = value;
    body["correction"] = correction;
    m_api->post(QString("/messages/%1/feedback").arg(a->data["id"].toInt()), body, this, [this, correction](const QJsonValue &v) {
        if (v.toObject()["example"].toBool()) emit say(tr("Saved as a training example"));
        else if (!correction.isEmpty()) emit say(tr("This answer cites no passage, so it cannot be used for training"));
    });
}

void AskPage::send() {
    const QString q = m_input->toPlainText().trimmed();
    if (q.isEmpty() || m_live) return;
    delete m_empty;
    m_empty = nullptr;
    m_input->clear();
    addQuestion(q);
    m_live = addAnswer();
    m_live->state->setText(tr("Starting"));
    m_send->setText(tr("Stop"));
    m_sources->hide();
    toBottom();
    m_token = QUuid::createUuid().toString();
    QJsonObject body;
    body["question"] = q;
    body["token"] = m_token;
    if (m_chat) body["chat"] = m_chat;
    if (m_set->currentData().toInt()) body["collections"] = QJsonArray() << m_set->currentData().toInt();
    m_reply = m_api->stream("/ask", body, this, [this](const QJsonObject &e) { event(e); }, [this](const QString &t) { end(t); });
}

void AskPage::stop() {
    QJsonObject b;
    b["token"] = m_token;
    m_api->post("/ask/stop", b, this);
}

void AskPage::event(const QJsonObject &e) {
    if (!m_live) return;
    const QString type = e["type"].toString();
    if (type == "chat") {
        m_chat = e["id"].toInt();
    } else if (type == "status") {
        m_live->state->setText(e["text"].toString() + "...");
    } else if (type == "thinking") {
        m_live->state->setText(tr("Thinking..."));
    } else if (type == "text") {
        m_live->text = e["replace"].toBool() ? e["text"].toString() : m_live->text + e["text"].toString();
        if (!m_paint.isActive()) m_paint.start();
    } else if (type == "sources") {
        m_live->data["sources"] = e["sources"];
        showSources(m_live->data, 0);
    } else if (type == "done") {
        m_live->data = e;
        complete(m_live);
        showSources(m_live->data, 0);
        m_live = nullptr;
    } else if (type == "error") {
        m_live->data["failed"] = true;
        m_live->data["text"] = e["text"];
        complete(m_live);
        m_live = nullptr;
    }
}

void AskPage::end(const QString &error) {
    if (m_live) {  // the stream ended without a final event
        m_live->data["failed"] = true;
        m_live->data["text"] = error.isEmpty() ? tr("The connection was lost before the answer was complete") : error;
        complete(m_live);
        m_live = nullptr;
    }
    m_send->setText(tr("Ask"));
    loadChats();
    toBottom();
}

void AskPage::toBottom() {
    QTimer::singleShot(30, this, [this]() { m_scroll->verticalScrollBar()->setValue(m_scroll->verticalScrollBar()->maximum()); });
}

void AskPage::showSources(const QJsonObject &message, int highlight) {
    const QJsonArray sources = message["sources"].toArray();
    while (m_sourceList->count() > 1) {
        QLayoutItem *i = m_sourceList->takeAt(0);
        if (i->widget()) {
            i->widget()->hide();
            i->widget()->deleteLater();
        }
        delete i;
    }
    m_sources->setVisible(!sources.isEmpty());
    const QJsonArray used = message["used"].toArray();
    QWidget *target = nullptr;
    for (const QJsonValue &x : sources) {
        const QJsonObject s = x.toObject();
        const int n = s["n"].toInt();
        QFrame *f = new QFrame;
        f->setObjectName("source");
        f->setProperty("on", n == highlight);
        QVBoxLayout *v = new QVBoxLayout(f);
        v->setContentsMargins(12, 9, 12, 9);
        v->setSpacing(4);
        QLabel *name = new QLabel(QString("<b>[%1] %2</b>").arg(n).arg(s["doc"].toString().toHtmlEscaped()));
        name->setWordWrap(true);
        v->addWidget(name);
        QStringList where;
        const bool calc = s["kind"].toString() == "calculated";
        if (calc) where << tr("Calculated from %1").arg(s["place"].toString());
        else if (!s["place"].toString().isEmpty()) where << s["place"].toString();
        if (message.contains("used") && !used.contains(n)) where << tr("not cited");
        if (!where.isEmpty()) v->addWidget(ui::soft(where.join(", ")));
        const QString full = s["text"].toString() + (calc ? "\n\n" + s["sql"].toString() : QString());
        const bool isLong = full.size() > 260 && n != highlight;
        QLabel *text = new QLabel(isLong ? full.left(250) + "..." : full);
        text->setTextFormat(Qt::PlainText);
        text->setWordWrap(true);
        text->setTextInteractionFlags(Qt::TextSelectableByMouse);
        v->addWidget(text);
        QHBoxLayout *h = new QHBoxLayout;
        if (isLong) {
            QPushButton *more = ui::button(tr("Show all"), "link");
            connect(more, &QPushButton::clicked, text, [=]() { text->setText(full); more->hide(); });
            h->addWidget(more);
        }
        QPushButton *open = ui::button(tr("Open file"), "link");
        const QUrl url = m_api->url(QString("/documents/%1/file").arg(s["doc_id"].toInt())).toString() + (s["page"].toInt() ? QString("#page=%1").arg(s["page"].toInt()) : QString());
        connect(open, &QPushButton::clicked, this, [url]() { QDesktopServices::openUrl(url); });
        h->addWidget(open);
        h->addStretch();
        v->addLayout(h);
        m_sourceList->insertWidget(m_sourceList->count() - 1, f);
        if (n == highlight) target = f;
    }
    if (target) QTimer::singleShot(40, target, [this, target]() { m_sourceScroll->ensureWidgetVisible(target, 0, 20); });
}
