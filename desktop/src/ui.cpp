#include "ui.h"

#include <QHeaderView>
#include <QLocale>
#include <QPainter>
#include <QRegularExpression>
#include <QScrollArea>
#include <QStyle>

namespace ui {

static QLabel *label(const QString &text, const char *role) {
    QLabel *l = new QLabel(text);
    l->setProperty("role", role);
    l->setWordWrap(true);
    l->setTextFormat(Qt::PlainText);
    return l;
}
QLabel *title(const QString &t) { return label(t, "title"); }
QLabel *heading(const QString &t) { return label(t, "heading"); }
QLabel *soft(const QString &t) { return label(t, "soft"); }

QPushButton *button(const QString &text, const char *kind) {
    QPushButton *b = new QPushButton(text);
    b->setProperty("kind", kind);
    b->setCursor(Qt::PointingHandCursor);
    return b;
}

QFrame *card(QVBoxLayout **layout) {
    QFrame *f = new QFrame;
    f->setProperty("role", "card");
    *layout = new QVBoxLayout(f);
    (*layout)->setContentsMargins(20, 16, 20, 16);
    (*layout)->setSpacing(10);
    return f;
}

QFrame *note(QLabel **l, const char *kind) {
    QFrame *f = new QFrame;
    f->setProperty("role", "note");
    f->setProperty("kind", kind);
    QVBoxLayout *v = new QVBoxLayout(f);
    v->setContentsMargins(14, 9, 14, 9);
    *l = new QLabel;
    (*l)->setWordWrap(true);
    (*l)->setTextFormat(Qt::PlainText);
    v->addWidget(*l);
    f->hide();
    return f;
}

QTableWidget *table(const QStringList &columns) {
    QTableWidget *t = new QTableWidget(0, columns.size());
    t->setHorizontalHeaderLabels(columns);
    t->verticalHeader()->hide();
    t->verticalHeader()->setDefaultSectionSize(34);
    t->setShowGrid(false);
    t->setEditTriggers(QAbstractItemView::NoEditTriggers);
    t->setSelectionBehavior(QAbstractItemView::SelectRows);
    t->setHorizontalScrollMode(QAbstractItemView::ScrollPerPixel);
    t->horizontalHeader()->setHighlightSections(false);
    t->horizontalHeader()->setDefaultAlignment(Qt::AlignLeft | Qt::AlignVCenter);
    t->setFrameShape(QFrame::NoFrame);
    return t;
}

QTableWidgetItem *cell(const QString &text, bool right) {
    QTableWidgetItem *i = new QTableWidgetItem(text);
    i->setTextAlignment((right ? Qt::AlignRight : Qt::AlignLeft) | Qt::AlignVCenter);
    i->setToolTip(text);
    return i;
}

void restyle(QWidget *w, const char *name, const QVariant &value) {
    if (w->property(name) == value) return;
    w->setProperty(name, value);
    w->style()->unpolish(w);
    w->style()->polish(w);
}

QString number(double n) { return QLocale(QLocale::English).toString(qint64(n)); }
QString gb(double mb) { return QString::number(mb / 1024, 'f', 1) + " GB"; }
QString percent(double x) { return QString::number(qRound(x * 100)) + "%"; }
QString count(double n, const QString &word) { return number(n) + " " + word + (n == 1 ? "" : "s"); }
QString fileSize(double b) {
    if (b > 1e9) return QString::number(b / 1e9, 'f', 1) + " GB";
    if (b > 1e6) return QString::number(b / 1e6, 'f', 1) + " MB";
    return QString::number(qMax(1, qRound(b / 1e3))) + " KB";
}

static QString inlineText(const QString &s) {
    QString t = s.toHtmlEscaped();
    t.replace(QRegularExpression("`([^`]+)`"), "<code>\\1</code>");
    t.replace(QRegularExpression("\\*\\*(.+?)\\*\\*"), "<b>\\1</b>");
    t.replace(QRegularExpression("\\[(\\d+)\\]"), "<a href=\"cite:\\1\" style=\"text-decoration:none\">[\\1]</a>");
    return t;
}

QString markdown(const QString &text) {
    static const QRegularExpression item("^\\s*([-*\\x{2022}]|\\d+[.)])\\s+"), rule("^\\s*\\|?[\\s:|-]+\\|?\\s*$"), head("^#{1,6}\\s+");
    const QStringList lines = text.split('\n');
    QString out;
    auto cells = [](QString l) {
        l = l.trimmed();
        if (l.startsWith('|')) l.remove(0, 1);
        if (l.endsWith('|')) l.chop(1);
        return l.split('|');
    };
    for (int i = 0; i < lines.size(); ++i) {
        const QString l = lines[i];
        if (l.startsWith("```")) {
            QStringList code;
            while (++i < lines.size() && !lines[i].startsWith("```")) code << lines[i];
            out += "<pre>" + code.join('\n').toHtmlEscaped() + "</pre>";
        } else if (l.trimmed().startsWith('|') && i + 1 < lines.size() && lines[i + 1].contains('-') && rule.match(lines[i + 1]).hasMatch()) {
            out += "<table border=\"1\" cellspacing=\"0\" cellpadding=\"6\" style=\"border-collapse:collapse\"><tr>";
            for (const QString &c : cells(l)) out += "<th align=\"left\">" + inlineText(c.trimmed()) + "</th>";
            out += "</tr>";
            for (i += 2; i < lines.size() && lines[i].contains('|'); ++i) {
                out += "<tr>";
                for (const QString &c : cells(lines[i])) out += "<td>" + inlineText(c.trimmed()) + "</td>";
                out += "</tr>";
            }
            --i;
            out += "</table>";
        } else if (head.match(l).hasMatch()) {
            out += "<p><b>" + inlineText(QString(l).remove(head)) + "</b></p>";
        } else if (item.match(l).hasMatch()) {
            const bool ordered = l.trimmed().at(0).isDigit();
            out += ordered ? "<ol>" : "<ul>";
            for (; i < lines.size() && item.match(lines[i]).hasMatch(); ++i) out += "<li>" + inlineText(QString(lines[i]).remove(item)) + "</li>";
            --i;
            out += ordered ? "</ol>" : "</ul>";
        } else if (!l.trimmed().isEmpty()) {
            out += "<p>" + inlineText(l) + "</p>";
        }
    }
    return out;
}

void clear(QLayout *layout) {
    while (QLayoutItem *i = layout->takeAt(0)) {
        if (i->widget()) i->widget()->deleteLater();
        else if (i->layout()) clear(i->layout());
        delete i;
    }
}

QWidget *scroll(QWidget *content) {
    QScrollArea *s = new QScrollArea;
    s->setWidget(content);
    s->setWidgetResizable(true);
    s->setFrameShape(QFrame::NoFrame);
    s->setHorizontalScrollBarPolicy(Qt::ScrollBarAsNeeded);
    return s;
}

}  // namespace ui

void LossChart::paintEvent(QPaintEvent *) {
    if (m_points.size() < 2) return;
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing);
    double top = 0;
    for (const QJsonValue &v : m_points) top = qMax(top, v.toArray().at(1).toDouble());
    top = top > 0 ? top * 1.05 : 1;
    const double first = m_points.first().toArray().at(0).toDouble(), last = m_points.last().toArray().at(0).toDouble();
    const QRectF r(48, 8, width() - 58, height() - 34);
    auto at = [&](const QJsonValue &v) {
        const QJsonArray a = v.toArray();
        return QPointF(r.left() + r.width() * (a.at(0).toDouble() - first) / qMax(1.0, last - first), r.bottom() - r.height() * a.at(1).toDouble() / top);
    };
    for (int i = 0; i <= 2; ++i) {
        const double y = r.bottom() - r.height() * i / 2;
        p.setPen(QColor("#dde2de"));
        p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y));
        p.setPen(QColor("#5b6763"));
        p.drawText(QRectF(0, y - 9, 42, 18), Qt::AlignRight | Qt::AlignVCenter, QString::number(top * i / 2, 'f', 2));
    }
    p.drawText(QRectF(r.left(), r.bottom() + 6, r.width(), 20), Qt::AlignLeft, "Training error by step (lower is better)");
    QPolygonF line;
    for (const QJsonValue &v : m_points) line << at(v);
    p.setPen(QPen(QColor("#0f5c4c"), 2));
    p.drawPolyline(line);
}
