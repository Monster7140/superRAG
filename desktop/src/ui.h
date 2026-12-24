#ifndef UI_H
#define UI_H

#include <QFrame>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QPushButton>
#include <QTableWidget>
#include <QVBoxLayout>

// Small building blocks shared by the pages.
namespace ui {
QLabel *title(const QString &text);
QLabel *heading(const QString &text);
QLabel *soft(const QString &text = QString());
QPushButton *button(const QString &text, const char *kind = "");
QFrame *card(QVBoxLayout **layout);
QFrame *note(QLabel **label, const char *kind);
QTableWidget *table(const QStringList &columns);
QTableWidgetItem *cell(const QString &text, bool right = false);
void restyle(QWidget *w, const char *name, const QVariant &value);
QString fileSize(double bytes);
QString gb(double mb);
QString number(double n);
QString percent(double x);
QString count(double n, const QString &word);
QString markdown(const QString &text);  // to the HTML subset of QTextBrowser
void clear(QLayout *layout);
QWidget *scroll(QWidget *content);
}

// Line chart of the training error.
class LossChart : public QWidget {
public:
    explicit LossChart(QWidget *parent = nullptr) : QWidget(parent) { setMinimumHeight(150); }
    void setData(const QJsonArray &points) { m_points = points; update(); }
protected:
    void paintEvent(QPaintEvent *) override;
private:
    QJsonArray m_points;
};

#endif
