#include "settingspage.h"

#include <QCheckBox>
#include <QComboBox>
#include <QDoubleSpinBox>
#include <QGridLayout>
#include <QLineEdit>
#include <QMessageBox>
#include <QWheelEvent>

#include "ui.h"

// Scrolling the page must not change a value under the mouse.
class NoWheel : public QObject {
public:
    explicit NoWheel(QObject *p) : QObject(p) {}
protected:
    bool eventFilter(QObject *o, QEvent *e) override {
        if (e->type() == QEvent::Wheel) { e->ignore(); return true; }
        return QObject::eventFilter(o, e);
    }
};

SettingsPage::SettingsPage(Api *api) : Page(api) {
    QWidget *inner = new QWidget;
    QVBoxLayout *v = new QVBoxLayout(inner);
    v->setContentsMargins(28, 22, 28, 28);
    v->setSpacing(14);
    v->addWidget(ui::title(tr("Settings")));
    v->addWidget(ui::soft(tr("Values that you do not change follow the hardware. On a faster computer they rise by themselves.")));
    m_body = new QVBoxLayout;
    m_body->setSpacing(14);
    v->addLayout(m_body);
    v->addStretch();
    QVBoxLayout *outer = new QVBoxLayout(this);
    outer->setContentsMargins(0, 0, 0, 0);
    outer->setSpacing(0);
    outer->addWidget(ui::scroll(inner), 1);
    QVBoxLayout *b;
    m_bar = ui::card(&b);
    QHBoxLayout *h = new QHBoxLayout;
    h->addWidget(new QLabel(tr("You have unsaved changes")), 1);
    QPushButton *no = ui::button(tr("Discard")), *yes = ui::button(tr("Save"), "main");
    connect(no, &QPushButton::clicked, this, &SettingsPage::opened);
    connect(yes, &QPushButton::clicked, this, &SettingsPage::save);
    h->addWidget(no);
    h->addWidget(yes);
    b->addLayout(h);
    m_bar->hide();
    outer->addWidget(m_bar);
}

void SettingsPage::opened() {
    m_changes = QJsonObject();
    m_bar->hide();
    m_api->get("/settings", this, [this](const QJsonValue &a) {
        m_api->get("/models", this, [this, a](const QJsonValue &b) { build(a.toObject()["settings"].toArray(), b.toObject(), a.toObject()["file"].toString()); });
    });
}

void SettingsPage::change(const QString &key, const QJsonValue &value) {
    m_changes[key] = value;
    m_bar->show();
}

void SettingsPage::save() {
    m_api->post("/settings", m_changes, this, [this](const QJsonValue &) {
        emit say(tr("Settings saved"));
        opened();
    });
}

bool SettingsPage::canLeave() {
    if (m_changes.isEmpty()) return true;
    const QMessageBox::StandardButton b = QMessageBox::question(this, tr("Settings"), tr("Save your changes?"), QMessageBox::Save | QMessageBox::Discard | QMessageBox::Cancel);
    if (b == QMessageBox::Cancel) return false;
    if (b == QMessageBox::Save) save();
    m_changes = QJsonObject();
    return true;
}

void SettingsPage::build(const QJsonArray &settings, const QJsonObject &models, const QString &file) {
    ui::clear(m_body);
    NoWheel *noWheel = new NoWheel(m_bar);
    QString group;
    QGridLayout *g = nullptr;
    for (const QJsonValue &x : settings) {
        const QJsonObject s = x.toObject();
        const QString key = s["key"].toString(), type = s["type"].toString();
        const QJsonArray extra = s["extra"].toArray();
        if (s["group"].toString() != group) {
            group = s["group"].toString();
            QVBoxLayout *c;
            QFrame *card = ui::card(&c);
            c->addWidget(ui::heading(group));
            g = new QGridLayout;
            g->setHorizontalSpacing(18);
            g->setVerticalSpacing(12);
            g->setColumnStretch(0, 1);
            c->addLayout(g);
            m_body->addWidget(card);
        }
        const int row = g->rowCount();
        QLabel *l = new QLabel("<b>" + s["label"].toString().toHtmlEscaped() + "</b>" + (s["help"].toString().isEmpty() ? QString() : "<br><span style=\"color:#5b6763\">" + s["help"].toString().toHtmlEscaped() + "</span>"));
        l->setWordWrap(true);
        g->addWidget(l, row, 0);
        QWidget *w = nullptr;
        if (type == "bool") {
            QCheckBox *c = new QCheckBox;
            c->setChecked(s["value"].toBool());
            connect(c, &QCheckBox::toggled, this, [=](bool on) { change(key, on); });
            w = c;
        } else if (type == "choice" || type.startsWith("model:")) {
            QComboBox *c = new QComboBox;
            if (type == "choice") {
                for (const QJsonValue &o : extra) c->addItem(o.toString());
            } else {
                const QString kind = type.mid(6);
                c->addItem(kind == "adapters" ? "none" : "auto");
                for (const QJsonValue &f : models[kind].toArray())
                    if (kind != "finetune" || f.toObject()["role"].toString() == "answer") c->addItem(f.toObject()["file"].toString());
            }
            c->setCurrentText(s["value"].toString());
            c->setSizeAdjustPolicy(QComboBox::AdjustToMinimumContentsLengthWithIcon);
            connect(c, &QComboBox::currentTextChanged, this, [=](const QString &t) { change(key, t); });
            w = c;
        } else if (type == "int") {
            QSpinBox *c = new QSpinBox;
            c->setRange(extra.at(0).toInt(), extra.at(1).toInt());
            c->setValue(s["value"].toInt());
            connect(c, static_cast<void (QSpinBox::*)(int)>(&QSpinBox::valueChanged), this, [=](int n) { change(key, n); });
            w = c;
        } else if (type == "float") {
            QDoubleSpinBox *c = new QDoubleSpinBox;
            const bool tiny = extra.at(1).toDouble() <= 0.1;
            c->setDecimals(tiny ? 6 : 2);
            c->setSingleStep(tiny ? 0.00001 : 0.05);
            c->setRange(extra.at(0).toDouble(), extra.at(1).toDouble());
            c->setValue(s["value"].toDouble());
            connect(c, static_cast<void (QDoubleSpinBox::*)(double)>(&QDoubleSpinBox::valueChanged), this, [=](double n) { change(key, n); });
            w = c;
        } else {
            QLineEdit *c = new QLineEdit(s["value"].toString());
            connect(c, &QLineEdit::textEdited, this, [=](const QString &t) { change(key, t); });
            w = c;
        }
        w->setFixedWidth(type == "bool" ? 24 : 240);
        w->installEventFilter(noWheel);
        w->setAccessibleName(s["label"].toString());
        g->addWidget(w, row, 1, Qt::AlignLeft | Qt::AlignVCenter);
        if (s["changed"].toBool()) {
            QPushButton *b = ui::button(tr("Reset"), "link");
            b->setToolTip(tr("Automatic value: %1").arg(s["auto"].toVariant().toString()));
            connect(b, &QPushButton::clicked, this, [=]() {
                QJsonObject o;
                o[key] = QJsonValue();
                m_api->post("/settings", o, this, [this](const QJsonValue &) { opened(); });
            });
            g->addWidget(b, row, 2);
        } else {
            QLabel *a = ui::soft(tr("Automatic"));
            a->setWordWrap(false);
            g->addWidget(a, row, 2);
        }
    }
    QLabel *f = ui::soft(tr("Your changes are saved in %1").arg(file));
    m_body->addWidget(f);
}
