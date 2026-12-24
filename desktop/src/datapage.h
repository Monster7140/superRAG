#ifndef DATAPAGE_H
#define DATAPAGE_H

#include <QLineEdit>
#include <QListWidget>

#include "mainwindow.h"

class DataPage : public Page {
    Q_OBJECT
public:
    explicit DataPage(Api *api);
    void opened() override { refresh(); }
    void tick() override { refresh(); }
    void status(const QJsonObject &s) override;
protected:
    void dragEnterEvent(QDragEnterEvent *e) override;
    void dragLeaveEvent(QDragLeaveEvent *) override;
    void dropEvent(QDropEvent *e) override;
private:
    void refresh();
    void fill();
    void add(const QStringList &paths);
    void addNext();
    void showDocument(const QJsonObject &d);
    void testSearch();
    QList<int> selected() const;

    QListWidget *m_sets;
    QTableWidget *m_table;
    QLineEdit *m_filter;
    QLabel *m_noteText, *m_title;
    QFrame *m_note, *m_drop;
    QPushButton *m_rename, *m_deleteSet, *m_again, *m_delete, *m_toggle, *m_move;
    QJsonArray m_docs, m_collections;
    QStringList m_queue;
    QJsonArray m_results;
    int m_total = 0, m_set = 0;
    bool m_busy = false, m_filling = false;
};

#endif
