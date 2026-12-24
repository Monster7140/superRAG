#include "tunepage.h"

#include <QDateTime>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFile>
#include <QFileDialog>
#include <QFormLayout>
#include <QHeaderView>
#include <QJsonDocument>
#include <QMessageBox>
#include <QPlainTextEdit>

TunePage::TunePage(Api *api) : Page(api) {
    QWidget *inner = new QWidget;
    QVBoxLayout *v = new QVBoxLayout(inner);
    v->setContentsMargins(28, 22, 28, 28);
    v->setSpacing(14);
    v->addWidget(ui::title(tr("Fine-tune")));
    v->addWidget(ui::soft(tr("Teach the models the words and questions of your work. Each run is tested on examples that it did not train on, and you decide whether to use the result.")));
    m_note = ui::note(&m_noteText, "warn");
    v->addWidget(m_note);

    QVBoxLayout *j;
    m_job = ui::card(&j);
    QHBoxLayout *jh = new QHBoxLayout;
    m_stage = ui::heading(QString());
    QPushButton *stop = ui::button(tr("Stop"), "danger");
    connect(stop, &QPushButton::clicked, this, [this]() { act("POST", "/finetune/stop", tr("Stopping")); });
    jh->addWidget(m_stage, 1);
    jh->addWidget(stop);
    j->addLayout(jh);
    m_bar = new QProgressBar;
    m_bar->setTextVisible(false);
    m_bar->setMaximum(1000);
    m_detail = ui::soft();
    m_chart = new LossChart;
    j->addWidget(m_bar);
    j->addWidget(m_detail);
    j->addWidget(m_chart);
    m_job->hide();
    v->addWidget(m_job);

    QVBoxLayout *e;
    QFrame *examples = ui::card(&e);
    e->addWidget(ui::heading(tr("1. Collect examples")));
    e->addWidget(ui::soft(tr("An example is a question, the right answer and the passage that contains it. The answer model can write them from your documents. Answers that you mark as correct on the Ask page are added too. 200 or more give useful results.")));
    QHBoxLayout *g = new QHBoxLayout;
    m_count = new QSpinBox;
    m_count->setRange(10, 5000);
    m_count->setSingleStep(50);
    m_count->setValue(200);
    m_from = new QComboBox;
    m_from->setMinimumWidth(160);
    m_generate = ui::button(tr("Write examples"), "main");
    connect(m_generate, &QPushButton::clicked, this, [this]() {
        QJsonObject p, b;
        p["count"] = m_count->value();
        if (m_from->currentData().toInt()) p["collections"] = QJsonArray() << m_from->currentData().toInt();
        b["kind"] = QString("generate");
        b["params"] = p;
        m_api->post("/finetune/start", b, this, [this](const QJsonValue &) { refresh(); });
    });
    g->addWidget(new QLabel(tr("Write")));
    g->addWidget(m_count);
    g->addWidget(new QLabel(tr("examples from")));
    g->addWidget(m_from);
    g->addWidget(m_generate);
    g->addStretch();
    e->addLayout(g);
    QHBoxLayout *t = new QHBoxLayout;
    m_pairText = ui::heading(QString());
    m_filter = new QLineEdit;
    m_filter->setPlaceholderText(tr("Find an example"));
    m_filter->setFixedWidth(180);
    connect(m_filter, &QLineEdit::textChanged, this, [this]() { m_offset = 0; loadPairs(); });
    QPushButton *add = ui::button(tr("Add")), *import = ui::button(tr("Import")), *exp = ui::button(tr("Export")), *wipe = ui::button(tr("Delete all"), "danger");
    connect(add, &QPushButton::clicked, this, [this]() { editPair(QJsonObject()); });
    connect(import, &QPushButton::clicked, this, [this]() {
        const QString f = QFileDialog::getOpenFileName(this, tr("Import examples"), QString(), tr("Examples") + " (*.jsonl *.json *.csv)");
        if (f.isEmpty()) return;
        m_api->uploadFile("/pairs/import", f, this, [this](const QJsonValue &r) {
            const QJsonObject o = r.toObject();
            QString text = tr("%1 added").arg(ui::count(o["added"].toInt(), "example"));
            if (o["skipped"].toInt()) text += tr(", %1 without a question or answer skipped").arg(o["skipped"].toInt());
            emit say(text);
            loadPairs();
        });
    });
    connect(exp, &QPushButton::clicked, this, [this]() {
        const QString f = QFileDialog::getSaveFileName(this, tr("Export examples"), "training-examples.jsonl", "JSONL (*.jsonl);;CSV (*.csv)");
        if (f.isEmpty()) return;
        QNetworkAccessManager *net = new QNetworkAccessManager(this);
        QNetworkReply *r = net->get(QNetworkRequest(m_api->url(QString("/pairs/export?fmt=") + (f.endsWith(".csv", Qt::CaseInsensitive) ? "csv" : "jsonl"))));
        connect(r, &QNetworkReply::finished, this, [=]() {
            QFile out(f);
            const bool ok = r->error() == QNetworkReply::NoError && out.open(QIODevice::WriteOnly) && out.write(r->readAll()) >= 0;
            emit say(ok ? tr("Examples saved") : tr("The file could not be saved"));
            net->deleteLater();
        });
    });
    connect(wipe, &QPushButton::clicked, this, [this]() {
        if (QMessageBox::question(this, tr("Delete all examples"), tr("Delete all examples? This cannot be undone.")) != QMessageBox::Yes) return;
        QJsonObject b;
        b["everything"] = true;
        m_api->post("/pairs/delete", b, this, [this](const QJsonValue &) { m_offset = 0; loadPairs(); });
    });
    t->addWidget(m_pairText, 1);
    t->addWidget(m_filter);
    for (QPushButton *b : {add, import, exp, wipe}) t->addWidget(b);
    e->addLayout(t);
    m_pairs = ui::table({tr("Use"), tr("Question"), tr("Answer"), tr("From"), QString()});
    m_pairs->horizontalHeader()->setSectionResizeMode(1, QHeaderView::Stretch);
    m_pairs->horizontalHeader()->setSectionResizeMode(2, QHeaderView::Stretch);
    m_pairs->setColumnWidth(0, 50);
    m_pairs->setColumnWidth(3, 90);
    m_pairs->setColumnWidth(4, 80);
    m_pairs->setFixedHeight(34 * 8 + 40);
    connect(m_pairs, &QTableWidget::itemChanged, this, [this](QTableWidgetItem *i) {
        if (i->column() != 0) return;
        QJsonObject b;
        b["id"] = i->data(Qt::UserRole).toInt();
        b["approved"] = i->checkState() == Qt::Checked;
        m_api->post("/pairs", b, this);
    });
    connect(m_pairs, &QTableWidget::cellDoubleClicked, this, [this](int row, int) { if (row < m_items.size()) editPair(m_items[row].toObject()); });
    e->addWidget(m_pairs);
    QHBoxLayout *pg = new QHBoxLayout;
    m_prev = ui::button(tr("Previous"));
    m_next = ui::button(tr("Next"));
    m_range = ui::soft();
    m_range->setWordWrap(false);
    connect(m_prev, &QPushButton::clicked, this, [this]() { m_offset = qMax(0, m_offset - 50); loadPairs(); });
    connect(m_next, &QPushButton::clicked, this, [this]() { m_offset += 50; loadPairs(); });
    pg->addWidget(ui::soft(tr("Double-click an example to edit it.")), 1);
    pg->addWidget(m_range);
    pg->addWidget(m_prev);
    pg->addWidget(m_next);
    e->addLayout(pg);
    v->addWidget(examples);

    QVBoxLayout *r;
    QFrame *training = ui::card(&r);
    r->addWidget(ui::heading(tr("2. Train")));
    QHBoxLayout *o = new QHBoxLayout;
    m_name = new QLineEdit;
    m_name->setPlaceholderText(tr("Optional"));
    m_name->setFixedWidth(200);
    m_epochs = new QSpinBox;
    m_epochs->setRange(1, 50);
    m_epochs->setValue(2);
    o->addWidget(new QLabel(tr("Name")));
    o->addWidget(m_name);
    o->addSpacing(14);
    o->addWidget(new QLabel(tr("Passes over the data")));
    o->addWidget(m_epochs);
    o->addStretch();
    r->addLayout(o);
    QHBoxLayout *two = new QHBoxLayout;
    two->setSpacing(30);
    auto column = [&](const QString &name, const QString &text, QPushButton *b) {
        QVBoxLayout *c = new QVBoxLayout;
        c->addWidget(ui::heading(name));
        c->addWidget(ui::soft(text));
        c->addStretch();
        c->addWidget(b, 0, Qt::AlignLeft);
        two->addLayout(c, 1);
    };
    m_search = ui::button(tr("Train the search model"), "main");
    m_answer = ui::button(tr("Train the answer model"));
    connect(m_search, &QPushButton::clicked, this, [this]() { train("search"); });
    connect(m_answer, &QPushButton::clicked, this, [this]() { train("answer"); });
    column(tr("Search model"), tr("Finds the right passage more often. Start here: it trains quickly, and better search improves every answer."), m_search);
    column(tr("Answer model"), tr("Learns the style and terms of your answers. It needs more memory and time. Facts still come from your documents."), m_answer);
    r->addLayout(two);
    r->addWidget(ui::soft(tr("While a model trains, questions and indexing wait. Batch size and other values are set for this computer and can be changed under Settings.")));
    v->addWidget(training);

    QVBoxLayout *rc;
    m_resultCard = ui::card(&rc);
    QHBoxLayout *rh = new QHBoxLayout;
    rh->addWidget(ui::heading(tr("Results")), 1);
    QPushButton *reset = ui::button(tr("Go back to the original models"));
    connect(reset, &QPushButton::clicked, this, [this]() { act("POST", "/finetune/reset", tr("The original models are in use again")); });
    rh->addWidget(reset);
    rc->addLayout(rh);
    m_results = new QVBoxLayout;
    m_results->setSpacing(8);
    rc->addLayout(m_results);
    v->addWidget(m_resultCard);
    v->addStretch();

    QVBoxLayout *outer = new QVBoxLayout(this);
    outer->setContentsMargins(0, 0, 0, 0);
    outer->addWidget(ui::scroll(inner));
}

void TunePage::act(const QByteArray &verb, const QString &path, const QString &done) {
    m_api->send(verb, path, QJsonObject(), this, [this, done](const QJsonValue &) {
        if (!done.isEmpty()) emit say(done);
        refresh();
    });
}

void TunePage::opened() {
    m_api->get("/collections", this, [this](const QJsonValue &v) {
        const QVariant keep = m_from->currentData();
        m_from->clear();
        m_from->addItem(tr("All datasets"), 0);
        for (const QJsonValue &c : v.toArray()) m_from->addItem(c.toObject()["name"].toString(), c.toObject()["id"].toInt());
        m_from->setCurrentIndex(qMax(0, m_from->findData(keep)));
    });
    m_api->get("/settings", this, [this](const QJsonValue &v) {
        for (const QJsonValue &x : v.toObject()["settings"].toArray())
            if (x.toObject()["key"].toString() == "train.epochs") m_epochs->setValue(x.toObject()["value"].toInt());
    });
    loadPairs();
    refresh();
}

void TunePage::refresh() {
    if (m_busy) return;
    m_busy = true;
    m_api->get("/finetune", this, [this](const QJsonValue &v) {
        m_busy = false;
        const QJsonObject s = v.toObject(), ready = s["ready"].toObject(), pairs = s["pairs"].toObject();
        QJsonObject job;
        for (const QJsonValue &x : s["jobs"].toArray())
            if (x.toObject()["status"].toString() == "running") job = x.toObject();
        bool search = false, answer = false;
        for (const QJsonValue &x : ready["bases"].toArray()) (x.toObject()["role"].toString() == "search" ? search : answer) = true;
        const bool can = ready["packages"].toBool() && ready["converter"].toBool() && job.isEmpty();
        m_generate->setEnabled(job.isEmpty());
        m_search->setEnabled(can && search);
        m_answer->setEnabled(can && answer);
        m_search->setToolTip(search ? QString() : tr("Needs a Qwen3-Embedding folder in models/finetune"));
        m_answer->setToolTip(answer ? QString() : tr("Needs an answer model folder in models/finetune"));
        QStringList notes, missing;
        for (const QJsonValue &x : ready["missing"].toArray()) missing << x.toString();
        if (!missing.isEmpty()) notes << tr("Training packages are not installed: %1. Run install-finetune in the scripts folder. Making and editing examples works without them.").arg(missing.join(", "));
        else if (!ready["gpu"].toBool()) notes << tr("No NVIDIA graphics card was found. Training works on the processor, but it is very slow.");
        if (missing.isEmpty() && (!search || !answer))
            notes << (search ? tr("Training the answer model needs its original model folder in models/finetune. See docs/MODELS.md.") : tr("Training needs the original model folders in models/finetune. See docs/MODELS.md."));
        m_noteText->setText(notes.join("\n"));
        m_note->setVisible(!notes.isEmpty());

        const double total = pairs["total"].toDouble(), approved = pairs["approved"].toDouble();
        m_pairText->setText(!total ? tr("No examples yet") : ui::count(approved, "approved example") + (total > approved ? tr(" of %1").arg(ui::number(total)) : QString()));
        if (total != m_lastTotal) {
            m_lastTotal = total;
            loadPairs();
        }
        m_job->setVisible(!job.isEmpty());
        if (!job.isEmpty()) {
            m_stage->setText(job["stage"].toString());
            m_bar->setValue(int(job["progress"].toDouble() * 1000));
            QStringList d;
            d << ui::percent(job["progress"].toDouble());
            if (job.contains("steps")) d << tr("step %1 of %2").arg(job["step"].toInt()).arg(job["steps"].toInt());
            const int left = job["left"].toInt();
            if (left > 90) d << tr("about %1 min left").arg(qRound(left / 60.0));
            else if (left > 0) d << tr("about %1 s left").arg(left);
            if (job["gpu_mb"].toInt()) d << tr("%1 graphics memory").arg(ui::gb(job["gpu_mb"].toDouble()));
            for (const char *k : {"device", "note"})
                if (!job[k].toString().isEmpty()) d << job[k].toString();
            m_detail->setText(d.join(", "));
            m_chart->setData(job["loss"].toArray());
            m_chart->setVisible(job["loss"].toArray().size() > 1);
        }
        showResults(s);
    }, [this](const QString &) { m_busy = false; });
}

void TunePage::showResults(const QJsonObject &state) {
    const QJsonObject active = state["active"].toObject();
    QJsonArray jobs;
    for (const QJsonValue &x : state["jobs"].toArray())
        if (x.toObject()["status"].toString() != "running" && x.toObject()["kind"].toString() != "generate") jobs << x;
    QJsonObject key;
    key["a"] = active;
    key["j"] = jobs;
    const QByteArray now = QJsonDocument(key).toJson();
    if (now == m_shown) return;  // nothing changed: keep buttons and scroll position
    m_shown = now;
    ui::clear(m_results);
    m_resultCard->setVisible(!jobs.isEmpty());
    for (const QJsonValue &x : jobs) {
        const QJsonObject o = x.toObject(), r = o["result"].toObject(), before = r["before"].toObject(), after = r["after"].toObject();
        const int id = o["id"].toInt();
        const bool search = o["kind"].toString() == "search", done = !r.isEmpty();
        QHBoxLayout *h = new QHBoxLayout;
        QString name = search ? tr("Search model") : tr("Answer model");
        const QString own = o["params"].toObject()["name"].toString();
        if (!own.isEmpty()) name += ": " + own;
        QLabel *n = new QLabel("<b>" + name.toHtmlEscaped() + "</b>, " + QDateTime::fromMSecsSinceEpoch(qint64(o["created"].toDouble() * 1000)).toString("yyyy-MM-dd HH:mm"));
        h->addWidget(n, 1);
        const QString file = r["file"].toString();
        const bool used = done && (file == active["embedding"].toString() || file == active["adapter"].toString());
        if (used) {
            QLabel *l = new QLabel(tr("In use"));
            l->setStyleSheet("color:#0f5c4c;font-weight:600");
            h->addWidget(l);
        } else {
            if (done) {
                QPushButton *use = ui::button(tr("Use this model"), r["better"].toBool() ? "main" : "");
                connect(use, &QPushButton::clicked, this, [=]() {
                    act("POST", QString("/finetune/%1/use").arg(id), search ? tr("In use. Your documents are being updated for the new search model.") : tr("In use from the next question"));
                });
                h->addWidget(use);
            }
            QPushButton *del = ui::button(tr("Remove"), "link");
            connect(del, &QPushButton::clicked, this, [=]() { act("DELETE", QString("/finetune/%1").arg(id)); });
            h->addWidget(del);
        }
        m_results->addLayout(h);
        QString text;
        if (done) {
            auto pair = [&](const char *k) { return ui::percent(before[k].toDouble()) + QString::fromUtf8(" \xe2\x86\x92 ") + ui::percent(after[k].toDouble()); };
            text = search ? tr("Right passage first: %1.  Right passage in the first 5: %2.").arg(pair("top1"), pair("top5"))
                          : tr("Match with approved answers: %1.  Right source cited: %2.").arg(pair("match"), pair("cited"));
            text += "\n" + tr("Tested on %1 that were not used for training. ").arg(ui::count(r["tested"].toInt(), "example"));
            text += r["better"].toBool() ? tr("The tuned model is better on this test.") : tr("The tuned model is not better on this test, so the original is the safer choice.");
        } else {
            text = o["error"].toString().isEmpty() ? tr("Stopped") : o["error"].toString();
        }
        m_results->addWidget(ui::soft(text));
    }
}

void TunePage::loadPairs() {
    const QString q = QString::fromLatin1(QUrl::toPercentEncoding(m_filter->text()));
    m_api->get(QString("/pairs?offset=%1&limit=50&q=").arg(m_offset) + q, this, [this](const QJsonValue &v) {
        const int total = v.toObject()["total"].toInt();
        m_items = v.toObject()["items"].toArray();
        if (m_items.isEmpty() && m_offset) { m_offset = 0; loadPairs(); return; }
        m_pairs->blockSignals(true);
        m_pairs->setRowCount(m_items.size());
        for (int i = 0; i < m_items.size(); ++i) {
            const QJsonObject o = m_items[i].toObject();
            QTableWidgetItem *use = new QTableWidgetItem;
            use->setFlags(Qt::ItemIsUserCheckable | Qt::ItemIsEnabled | Qt::ItemIsSelectable);
            use->setCheckState(o["approved"].toInt() ? Qt::Checked : Qt::Unchecked);
            use->setData(Qt::UserRole, o["id"].toInt());
            m_pairs->setItem(i, 0, use);
            m_pairs->setItem(i, 1, ui::cell(o["question"].toString()));
            m_pairs->setItem(i, 2, ui::cell(o["answer"].toString().simplified()));
            m_pairs->setItem(i, 3, ui::cell(o["passage"].toString().isEmpty() ? tr("no passage") : o["origin"].toString()));
            QPushButton *del = ui::button(tr("Delete"), "link");
            const int id = o["id"].toInt();
            connect(del, &QPushButton::clicked, this, [this, id]() {
                QJsonObject b;
                b["ids"] = QJsonArray() << id;
                m_api->post("/pairs/delete", b, this, [this](const QJsonValue &) { loadPairs(); });
            });
            m_pairs->setCellWidget(i, 4, del);
        }
        m_pairs->blockSignals(false);
        m_range->setText(total ? tr("%1 to %2 of %3").arg(m_offset + 1).arg(m_offset + m_items.size()).arg(ui::number(total)) : QString());
        m_prev->setEnabled(m_offset > 0);
        m_next->setEnabled(m_offset + m_items.size() < total);
    });
}

void TunePage::editPair(const QJsonObject &p) {
    QDialog d(this);
    d.setWindowTitle(p.isEmpty() ? tr("Add example") : tr("Edit example"));
    d.resize(640, 520);
    QVBoxLayout *l = new QVBoxLayout(&d);
    QPlainTextEdit *q = new QPlainTextEdit(p["question"].toString()), *a = new QPlainTextEdit(p["answer"].toString()), *c = new QPlainTextEdit(p["passage"].toString());
    q->setMaximumHeight(70);
    l->addWidget(new QLabel(tr("Question")));
    l->addWidget(q);
    l->addWidget(new QLabel(tr("Answer")));
    l->addWidget(a, 1);
    l->addWidget(new QLabel(tr("Passage that contains the answer")));
    l->addWidget(c, 2);
    QDialogButtonBox *bb = new QDialogButtonBox;
    bb->addButton(tr("Save"), QDialogButtonBox::AcceptRole);
    bb->addButton(tr("Cancel"), QDialogButtonBox::RejectRole);
    connect(bb, &QDialogButtonBox::accepted, &d, &QDialog::accept);
    connect(bb, &QDialogButtonBox::rejected, &d, &QDialog::reject);
    l->addWidget(bb);
    if (d.exec() != QDialog::Accepted) return;
    QJsonObject b;
    if (!p.isEmpty()) b["id"] = p["id"];
    b["question"] = q->toPlainText();
    b["answer"] = a->toPlainText();
    b["passage"] = c->toPlainText();
    m_api->post("/pairs", b, this, [this](const QJsonValue &) { loadPairs(); refresh(); });
}

void TunePage::train(const QString &kind) {
    QJsonObject p, b;
    p["name"] = m_name->text().trimmed();
    p["epochs"] = m_epochs->value();
    b["kind"] = kind;
    b["params"] = p;
    m_api->post("/finetune/start", b, this, [this](const QJsonValue &) { refresh(); });
}
