#include "modelspage.h"

#include <QDesktopServices>
#include <QGridLayout>
#include <QHeaderView>

#include "ui.h"

ModelsPage::ModelsPage(Api *api) : Page(api) {
    QWidget *inner = new QWidget;
    QVBoxLayout *v = new QVBoxLayout(inner);
    v->setContentsMargins(28, 22, 28, 28);
    v->setSpacing(14);
    QHBoxLayout *h = new QHBoxLayout;
    QVBoxLayout *t = new QVBoxLayout;
    t->addWidget(ui::title(tr("Models")));
    t->addWidget(ui::soft(tr("To use another model, copy its .gguf file into the matching folder and press Check again.")));
    h->addLayout(t, 1);
    QPushButton *again = ui::button(tr("Check again")), *open = ui::button(tr("Open models folder"));
    connect(again, &QPushButton::clicked, this, &ModelsPage::opened);
    connect(open, &QPushButton::clicked, this, [this]() {
        m_api->get("/models", this, [](const QJsonValue &m) { QDesktopServices::openUrl(QUrl::fromLocalFile(m.toObject()["folder"].toString())); });
    });
    h->addWidget(again, 0, Qt::AlignTop);
    h->addWidget(open, 0, Qt::AlignTop);
    v->addLayout(h);
    m_body = new QVBoxLayout;
    m_body->setSpacing(14);
    m_body->addWidget(ui::soft(tr("Checking this computer")));
    v->addLayout(m_body);
    v->addStretch();
    QVBoxLayout *outer = new QVBoxLayout(this);
    outer->setContentsMargins(0, 0, 0, 0);
    outer->addWidget(ui::scroll(inner));
}

void ModelsPage::opened() {
    m_api->get("/hardware", this, [this](const QJsonValue &a) {
        m_api->get("/models", this, [this, a](const QJsonValue &b) {
            m_api->get("/settings", this, [this, a, b](const QJsonValue &c) { build(a.toObject(), b.toObject(), c.toObject()["settings"].toArray()); });
        });
    });
}

void ModelsPage::choose(const QString &key, const QJsonValue &value) {
    QJsonObject b;
    b[key] = value;
    m_api->post("/settings", b, this, [this](const QJsonValue &) {
        emit say(tr("Saved. The model loads with the next question."));
        opened();
    });
}

static void line(QGridLayout *g, const QString &a, const QString &b) {
    if (b.isEmpty()) return;
    const int r = g->rowCount();
    QLabel *l = ui::soft(a);
    l->setWordWrap(false);
    g->addWidget(l, r, 0, Qt::AlignTop);
    QLabel *v = new QLabel(b);
    v->setWordWrap(true);
    g->addWidget(v, r, 1);
    g->setColumnStretch(1, 1);
}

void ModelsPage::build(const QJsonObject &x, const QJsonObject &m, const QJsonArray &settings) {
    ui::clear(m_body);
    const QJsonObject hw = x["hardware"].toObject(), plan = x["plan"].toObject(), gpu = hw["gpu"].toObject();
    QMap<QString, QJsonObject> set;
    for (const QJsonValue &s : settings) set[s.toObject()["key"].toString()] = s.toObject();
    for (const QJsonValue &n : plan["notes"].toArray()) {
        QLabel *l;
        QFrame *f = ui::note(&l, "warn");
        l->setText(n.toString());
        m_body->addWidget(f);
        f->show();
    }
    QHBoxLayout *two = new QHBoxLayout;
    two->setSpacing(14);
    QVBoxLayout *c;
    QFrame *pc = ui::card(&c);
    c->addWidget(ui::heading(tr("This computer")));
    QGridLayout *g = new QGridLayout;
    g->setHorizontalSpacing(18);
    line(g, tr("Graphics card"), gpu.isEmpty() ? tr("No NVIDIA card found") : gpu["name"].toString() + ", " + ui::gb(gpu["vram_mb"].toDouble()));
    line(g, tr("Driver"), gpu["driver"].toString());
    line(g, tr("Processor"), tr("%1, %2 cores").arg(hw["cpu"].toString()).arg(hw["cores"].toInt()));
    line(g, tr("Memory"), ui::gb(hw["ram_mb"].toDouble()));
    const QString be = plan["backend"].toString();
    line(g, tr("Runs on"), be == "cuda" ? tr("NVIDIA GPU") : be == "vulkan" ? tr("GPU (Vulkan)") : tr("Processor"));
    line(g, tr("Memory for models"), tr("about %1").arg(ui::gb(plan["estimate_mb"].toDouble())));
    c->addLayout(g);
    c->addStretch();
    two->addWidget(pc, 1);
    QFrame *autos = ui::card(&c);
    c->addWidget(ui::heading(tr("Automatic settings")));
    g = new QGridLayout;
    g->setHorizontalSpacing(18);
    for (const char *k : {"llm.context", "search.rerank_k", "search.final_k", "index.embed_batch", "train.search_batch"}) {
        const QJsonObject s = set[k];
        line(g, s["label"].toString(), ui::number(s["value"].toDouble()) + (s["changed"].toBool() ? tr(" (yours, automatic is %1)").arg(ui::number(s["auto"].toDouble())) : QString()));
    }
    c->addLayout(g);
    QPushButton *speed = ui::button(tr("Measure speed"));
    QLabel *result = ui::soft();
    connect(speed, &QPushButton::clicked, this, [=]() {
        speed->setEnabled(false);
        result->setText(tr("Measuring. The first run also loads the model."));
        m_api->post("/models/test", QJsonObject(), speed, [=](const QJsonValue &v) {
            speed->setEnabled(true);
            const QJsonObject o = v.toObject();
            result->setText(tr("Writes %1 and reads %2 tokens per second.").arg(o["write"].toDouble()).arg(ui::number(o["read"].toDouble())));
        }, [=](const QString &t) { speed->setEnabled(true); result->setText(t); });
    });
    c->addWidget(speed, 0, Qt::AlignLeft);
    c->addWidget(result);
    c->addStretch();
    two->addWidget(autos, 1);
    m_body->addLayout(two);

    const QStringList kinds = {"llm", "embedding", "reranker"}, names = {tr("Answer model"), tr("Search model"), tr("Reranker")};
    for (int i = 0; i < kinds.size(); ++i) {
        const QString key = "models." + kinds[i], active = m["active"].toObject()[kinds[i]].toString();
        QFrame *card = ui::card(&c);
        QHBoxLayout *h = new QHBoxLayout;
        h->addWidget(ui::heading(names[i]), 1);
        if (set[key]["value"].toString() != "auto") {
            QPushButton *b = ui::button(tr("Choose automatically"), "link");
            connect(b, &QPushButton::clicked, this, [=]() { choose(key, QJsonValue()); });
            h->addWidget(b);
        } else {
            QLabel *l = ui::soft(tr("Chosen automatically"));
            l->setWordWrap(false);
            h->addWidget(l);
        }
        c->addLayout(h);
        const QJsonArray files = m[kinds[i]].toArray();
        if (files.isEmpty()) c->addWidget(ui::soft(tr("No model in models/%1.").arg(kinds[i])));
        for (const QJsonValue &v : files) {
            const QJsonObject f = v.toObject();
            const QString file = f["file"].toString();
            QHBoxLayout *r = new QHBoxLayout;
            QString text = "<b>" + file.toHtmlEscaped() + "</b><br><span style=\"color:#5b6763\">" + ui::gb(f["size_mb"].toDouble());
            if (!f["ok"].toBool()) text += ", " + f["error"].toString().toHtmlEscaped();
            else if (f["context"].toInt()) text += tr(", up to %1 tokens").arg(ui::number(f["context"].toInt()));
            if (f.contains("tuned")) text += tr(", tuned on your data");
            QLabel *l = new QLabel(text + "</span>");
            l->setWordWrap(true);
            r->addWidget(l, 1);
            if (file == active) {
                QLabel *u = new QLabel(tr("In use"));
                u->setStyleSheet("color:#0f5c4c;font-weight:600");
                r->addWidget(u);
            } else {
                QPushButton *b = ui::button(tr("Use"));
                b->setEnabled(f["ok"].toBool());
                connect(b, &QPushButton::clicked, this, [=]() { choose(key, file); });
                r->addWidget(b);
            }
            c->addLayout(r);
        }
        m_body->addWidget(card);
    }

    QFrame *sug = ui::card(&c);
    QStringList want;
    for (const QJsonValue &v : x["upgrades"].toArray()) {
        const QJsonObject u = v.toObject();
        if (!u["installed"].toBool())
            want << QString("%1: %2 (%3 GB)\n%4").arg(names.value(kinds.indexOf(u["kind"].toString())), u["file"].toString(), QString::number(u["size_gb"].toDouble(), 'f', 1), u["url"].toString());
    }
    c->addWidget(ui::heading(want.isEmpty() ? tr("You have the suggested models for this computer") : tr("Suggested for this computer")));
    if (!want.isEmpty()) {
        QLabel *l = ui::soft(want.join("\n\n"));
        l->setTextInteractionFlags(Qt::TextSelectableByMouse);
        c->addWidget(l);
    }
    c->addWidget(ui::soft(tr("Suggestions for other graphics cards")));
    QTableWidget *t = ui::table({tr("Graphics memory"), tr("Answer model"), tr("Search model")});
    const QJsonArray tiers = x["tiers"].toArray();
    t->setRowCount(tiers.size());
    for (int i = 0; i < tiers.size(); ++i) {
        const QJsonObject o = tiers[i].toObject();
        const int gbs = o["vram_gb"].toInt();
        t->setItem(i, 0, ui::cell(gbs ? QString("%1 GB").arg(gbs) : tr("None")));
        t->setItem(i, 1, ui::cell(o["llm"].toObject()["file"].toString()));
        t->setItem(i, 2, ui::cell(o["embedding"].toObject()["file"].toString()));
    }
    t->setSelectionMode(QAbstractItemView::NoSelection);
    t->horizontalHeader()->setSectionResizeMode(QHeaderView::Stretch);
    t->setFixedHeight(34 * tiers.size() + 38);
    t->setVerticalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    c->addWidget(t);
    m_body->addWidget(sug);
}
