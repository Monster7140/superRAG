#ifndef TUNEPAGE_H
#define TUNEPAGE_H

#include <QComboBox>
#include <QLineEdit>
#include <QSpinBox>

#include "mainwindow.h"
#include "ui.h"

class TunePage : public Page {
    Q_OBJECT
public:
    explicit TunePage(Api *api);
    void opened() override;
    void tick() override { refresh(); }
private:
    void refresh();
    void loadPairs();
    void editPair(const QJsonObject &pair);
    void showResults(const QJsonObject &state);
    void train(const QString &kind);
    void act(const QByteArray &verb, const QString &path, const QString &done = QString());

    QFrame *m_note, *m_job;
    QLabel *m_noteText, *m_stage, *m_detail, *m_pairText, *m_range;
    QProgressBar *m_bar;
    LossChart *m_chart;
    QSpinBox *m_count, *m_epochs;
    QComboBox *m_from;
    QPushButton *m_generate, *m_search, *m_answer, *m_prev, *m_next;
    QLineEdit *m_name, *m_filter;
    QTableWidget *m_pairs;
    QVBoxLayout *m_results;
    QFrame *m_resultCard;
    QJsonArray m_items;
    QByteArray m_shown;
    int m_offset = 0;
    double m_lastTotal = -1;
    bool m_busy = false;
};

#endif
