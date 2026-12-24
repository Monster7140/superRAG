#include "datapage.h"

#include <QDialog>
#include <QDragEnterEvent>
#include <QFileDialog>
#include <QHeaderView>
#include <QInputDialog>
#include <QMenu>
#include <QMessageBox>
#include <QMimeData>
#include <QPlainTextEdit>
#include <QProgressBar>
#include <QDesktopServices>

#include "ui.h"

DataPage::DataPage(Api *api) : Page(api) {
    setAcceptDrops(true);
    QVBoxLayout *v = new QVBoxLayout(this);
    v->setContentsMargins(28, 22, 28, 22);
    v->setSpacing(12);
    QHBoxLayout *head = new QHBoxLayout;
    QVBoxLayout *t = new QVBoxLayout;
    t->addWidget(ui::title(tr("Data")));
    t->addWidget(ui::soft(tr("Add the files that SuperRAG may use. They are copied into the data folder on this computer and never leave it.")));
    head->addLayout(t, 1);
    QPushButton *test = ui::button(tr("Test search"));
    connect(test, &QPushButton::clicked, this, &DataPage::testSearch);
    head->addWidget(test, 0, Qt::AlignTop);
    v->addLayout(head);
    m_note = ui::note(&m_noteText, "warn");
    v->addWidget(m_note);

    QHBoxLayout *h = new QHBoxLayout;
    h->setSpacing(18);
    QVBoxLayout *l = new QVBoxLayout;
    l->addWidget(ui::heading(tr("Datasets")));
    m_sets = new QListWidget;
    m_sets->setFixedWidth(200);
    connect(m_sets, &QListWidget::currentRowChanged, this, [this](int row) {
        if (m_filling || row < 0) return;
        m_set = m_sets->item(row)->data(Qt::UserRole).toInt();
        m_table->clearSelection();
        refresh();
    });
    l->addWidget(m_sets, 1);
    QPushButton *fresh = ui::button(tr("New dataset"));
    connect(fresh, &QPushButton::clicked, this, [this]() {
        const QString name = QInputDialog::getText(this, tr("New dataset"), tr("Name")).trimmed();
        if (name.isEmpty()) return;
        QJsonObject b;
        b["name"] = name;
        m_api->post("/collections", b, this, [this](const QJsonValue &r) { m_set = r.toObject()["id"].toInt(); refresh(); });
    });
    l->addWidget(fresh);
    h->addLayout(l);

    QVBoxLayout *r = new QVBoxLayout;
    r->setSpacing(12);
    m_drop = new QFrame;
    m_drop->setObjectName("drop");
    QVBoxLayout *d = new QVBoxLayout(m_drop);
    d->setContentsMargins(16, 16, 16, 14);
    QLabel *hint = new QLabel(tr("Drop files or folders here"));
    hint->setAlignment(Qt::AlignCenter);
    d->addWidget(hint);
    QHBoxLayout *db = new QHBoxLayout;
    QPushButton *files = ui::button(tr("Choose files"), "main"), *folder = ui::button(tr("Choose a folder"));
    connect(files, &QPushButton::clicked, this, [this]() {
        add(QFileDialog::getOpenFileNames(this, tr("Choose files"), QString(),
            tr("Documents") + " (*.pdf *.xlsx *.xlsm *.xls *.csv *.tsv *.docx *.docm *.pptx *.pptm *.hwp *.hwpx *.odt *.ods *.odp *.rtf *.txt *.md *.html *.htm *.json *.jsonl *.xml *.eml *.msg *.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp);;" + tr("All files") + " (*)"));
    });
    connect(folder, &QPushButton::clicked, this, [this]() {
        const QString p = QFileDialog::getExistingDirectory(this, tr("Choose a folder"));
        if (!p.isEmpty()) add(QStringList() << p);
    });
    db->addStretch();
    db->addWidget(files);
    db->addWidget(folder);
    db->addStretch();
    d->addLayout(db);
    QLabel *kinds = ui::soft(tr("PDF, Excel, CSV, Word, PowerPoint, HWP, OpenDocument, text, HTML, e-mail and pictures"));
    kinds->setAlignment(Qt::AlignCenter);
    d->addWidget(kinds);
    r->addWidget(m_drop);

    QVBoxLayout *c;
    QFrame *card = ui::card(&c);
    QHBoxLayout *ch = new QHBoxLayout;
    m_title = ui::heading(QString());
    ch->addWidget(m_title, 1);
    m_rename = ui::button(tr("Rename"), "link");
    m_deleteSet = ui::button(tr("Delete dataset"), "link");
    connect(m_rename, &QPushButton::clicked, this, [this]() {
        const QString name = QInputDialog::getText(this, tr("Rename dataset"), tr("Name"), QLineEdit::Normal, m_title->text()).trimmed();
        if (name.isEmpty()) return;
        QJsonObject b;
        b["name"] = name;
        m_api->send("PATCH", QString("/collections/%1").arg(m_set), b, this, [this](const QJsonValue &) { refresh(); });
    });
    connect(m_deleteSet, &QPushButton::clicked, this, [this]() {
        if (QMessageBox::question(this, tr("Delete dataset"), tr("Delete %1 and its files from SuperRAG? Your original files stay where they are.").arg(m_title->text())) != QMessageBox::Yes) return;
        m_api->send("DELETE", QString("/collections/%1").arg(m_set), QJsonObject(), this, [this](const QJsonValue &) { m_set = 0; refresh(); });
    });
    ch->addWidget(m_rename);
    ch->addWidget(m_deleteSet);
    m_filter = new QLineEdit;
    m_filter->setPlaceholderText(tr("Find a file"));
    m_filter->setFixedWidth(190);
    connect(m_filter, &QLineEdit::textChanged, this, [this]() { fill(); });
    ch->addWidget(m_filter);
    c->addLayout(ch);
    m_table = ui::table({tr("File"), tr("Size"), tr("Passages"), tr("Status"), tr("In answers")});
    m_table->horizontalHeader()->setSectionResizeMode(0, QHeaderView::Stretch);
    m_table->setSelectionMode(QAbstractItemView::ExtendedSelection);
    m_table->setColumnWidth(1, 85);
    m_table->setColumnWidth(2, 85);
    m_table->setColumnWidth(3, 170);
    m_table->setColumnWidth(4, 90);
    c->addWidget(m_table, 1);
    QHBoxLayout *cb = new QHBoxLayout;
    m_again = ui::button(tr("Read again"));
    m_toggle = ui::button(tr("Use or skip in answers"));
    m_move = ui::button(tr("Move to"));
    m_delete = ui::button(tr("Delete"), "danger");
    connect(m_table, &QTableWidget::cellDoubleClicked, this, [this](int row, int) {
        const int id = m_table->item(row, 0)->data(Qt::UserRole).toInt();
        for (const QJsonValue &x : m_docs)
            if (x.toObject()["id"].toInt() == id) { showDocument(x.toObject()); return; }
    });
    auto idsBody = [this]() {
        QJsonArray a;
        for (int i : selected()) a << i;
        QJsonObject b;
        b["ids"] = a;
        return b;
    };
    connect(m_again, &QPushButton::clicked, this, [=]() { m_api->post("/documents/reindex", idsBody(), this, [this](const QJsonValue &) { refresh(); }); });
    connect(m_delete, &QPushButton::clicked, this, [=]() {
        if (QMessageBox::question(this, tr("Delete files"), tr("Delete %1 from SuperRAG? Your original files stay where they are.").arg(ui::count(selected().size(), "file"))) != QMessageBox::Yes) return;
        m_api->post("/documents/delete", idsBody(), this, [this](const QJsonValue &) { m_table->clearSelection(); refresh(); });
    });
    connect(m_toggle, &QPushButton::clicked, this, [this]() {
        const QList<int> ids = selected();
        for (const QJsonValue &x : m_docs) {
            const QJsonObject o = x.toObject();
            if (!ids.contains(o["id"].toInt())) continue;
            QJsonObject b;
            b["enabled"] = !o["enabled"].toInt();
            m_api->send("PATCH", QString("/documents/%1").arg(o["id"].toInt()), b, this, [this](const QJsonValue &) { refresh(); });
        }
    });
    connect(m_move, &QPushButton::clicked, this, [this]() {
        QMenu menu;
        for (const QJsonValue &x : m_collections) {
            const int id = x.toObject()["id"].toInt();
            if (id != m_set) menu.addAction(x.toObject()["name"].toString())->setData(id);
        }
        QAction *a = menu.isEmpty() ? nullptr : menu.exec(m_move->mapToGlobal(QPoint(0, m_move->height())));
        if (!a) return;
        for (int id : selected()) {
            QJsonObject b;
            b["collection"] = a->data().toInt();
            m_api->send("PATCH", QString("/documents/%1").arg(id), b, this, [this](const QJsonValue &) { refresh(); });
        }
    });
    auto enable = [this]() {
        const bool any = !m_table->selectionModel()->selectedRows().isEmpty();
        for (QPushButton *b : {m_again, m_toggle, m_move, m_delete}) b->setEnabled(any);
    };
    connect(m_table, &QTableWidget::itemSelectionChanged, this, enable);
    cb->addWidget(ui::soft(tr("Double-click a file to see the text that was read.")), 1);
    for (QPushButton *b : {m_again, m_toggle, m_move, m_delete}) { b->setEnabled(false); cb->addWidget(b); }
    c->addLayout(cb);
    r->addWidget(card, 1);
    h->addLayout(r, 1);
    v->addLayout(h, 1);
}

void DataPage::status(const QJsonObject &s) {
    const QJsonObject ix = s["indexing"].toObject();
    const QJsonArray re = ix["reembed"].toArray();
    if (!ix["blocked"].toString().isEmpty()) m_noteText->setText(tr("Indexing is waiting. %1").arg(ix["blocked"].toString()));
    else if (re.size() == 2 && re.at(1).toInt()) m_noteText->setText(tr("The search model changed. Updating %1 of %2 passages.").arg(ui::number(re.at(0).toInt()), ui::number(re.at(1).toInt())));
    else { m_note->hide(); return; }
    m_note->show();
}

void DataPage::refresh() {
    if (m_busy) return;
    m_busy = true;
    m_api->get("/collections", this, [this](const QJsonValue &v) {
        m_collections = v.toArray();
        m_filling = true;
        int total = 0, row = 0;
        for (const QJsonValue &c : m_collections) total += c.toObject()["docs"].toInt();
        while (m_sets->count() > m_collections.size() + 1) delete m_sets->takeItem(m_sets->count() - 1);
        while (m_sets->count() < m_collections.size() + 1) m_sets->addItem(QString());
        m_sets->item(0)->setText(tr("All (%1)").arg(total));
        m_sets->item(0)->setData(Qt::UserRole, 0);
        QString name = tr("All files");
        for (int i = 0; i < m_collections.size(); ++i) {
            const QJsonObject o = m_collections[i].toObject();
            m_sets->item(i + 1)->setText(QString("%1 (%2)").arg(o["name"].toString()).arg(o["docs"].toInt()));
            m_sets->item(i + 1)->setData(Qt::UserRole, o["id"].toInt());
            if (o["id"].toInt() == m_set) { row = i + 1; name = o["name"].toString(); }
        }
        if (!row) m_set = 0;
        m_sets->setCurrentRow(row);
        m_title->setText(name);
        m_rename->setVisible(m_set);
        m_deleteSet->setVisible(m_set && m_collections.size() > 1);
        m_filling = false;
        m_api->get("/documents" + (m_set ? QString("?collection=%1").arg(m_set) : QString()), this, [this](const QJsonValue &d) {
            m_busy = false;
            if (m_docs == d.toArray()) return;
            m_docs = d.toArray();
            fill();
        }, [this](const QString &) { m_busy = false; });
    }, [this](const QString &) { m_busy = false; });
}

QList<int> DataPage::selected() const {
    QList<int> ids;
    for (const QModelIndex &i : m_table->selectionModel()->selectedRows()) ids << m_table->item(i.row(), 0)->data(Qt::UserRole).toInt();
    return ids;
}

void DataPage::fill() {
    const QList<int> keep = selected();
    const QString f = m_filter->text().trimmed();
    QList<QJsonObject> rows;
    for (const QJsonValue &x : m_docs)
        if (f.isEmpty() || x.toObject()["name"].toString().contains(f, Qt::CaseInsensitive)) rows << x.toObject();
    m_table->setUpdatesEnabled(false);
    m_table->blockSignals(true);
    m_table->setRowCount(rows.size());
    m_table->clearSelection();
    for (int i = 0; i < rows.size(); ++i) {
        const QJsonObject &o = rows[i];
        const QString st = o["status"].toString();
        QTableWidgetItem *name = ui::cell(o["name"].toString());
        name->setData(Qt::UserRole, o["id"].toInt());
        if (!o["warnings"].toString().isEmpty()) name->setToolTip(o["name"].toString() + "\n" + o["warnings"].toString());
        m_table->setItem(i, 0, name);
        m_table->setItem(i, 1, ui::cell(ui::fileSize(o["size"].toDouble()), true));
        m_table->setItem(i, 2, ui::cell(o["chunks"].toInt() ? ui::number(o["chunks"].toInt()) : QString(), true));
        QString text = st == "ready" ? (o["warnings"].toString().isEmpty() ? tr("Ready") : tr("Ready, with a note")) : st == "error" ? tr("Not read: %1").arg(o["error"].toString())
                     : st == "queued" ? tr("Waiting") : (st == "reading" ? tr("Reading %1") : tr("Indexing %1")).arg(ui::percent(o["progress"].toDouble()));
        QTableWidgetItem *state = ui::cell(text);
        if (st == "error") state->setForeground(QColor("#a8321f"));
        else if (st == "ready") state->setForeground(QColor("#0f5c4c"));
        m_table->setItem(i, 3, state);
        m_table->setItem(i, 4, ui::cell(o["enabled"].toInt() ? tr("Used") : tr("Skipped")));
    }
    m_table->blockSignals(false);
    QItemSelection sel;
    for (int i = 0; i < rows.size(); ++i)
        if (keep.contains(rows[i]["id"].toInt())) sel.select(m_table->model()->index(i, 0), m_table->model()->index(i, 4));
    m_table->selectionModel()->select(sel, QItemSelectionModel::ClearAndSelect);
    m_table->setUpdatesEnabled(true);
}

void DataPage::dragEnterEvent(QDragEnterEvent *e) {
    if (!e->mimeData()->hasUrls()) return;
    ui::restyle(m_drop, "over", true);
    e->acceptProposedAction();
}
void DataPage::dragLeaveEvent(QDragLeaveEvent *) { ui::restyle(m_drop, "over", false); }
void DataPage::dropEvent(QDropEvent *e) {
    ui::restyle(m_drop, "over", false);
    QStringList paths;
    for (const QUrl &u : e->mimeData()->urls())
        if (u.isLocalFile()) paths << u.toLocalFile();
    add(paths);
}

void DataPage::add(const QStringList &paths) {
    if (paths.isEmpty()) return;
    const bool idle = m_queue.isEmpty();
    m_queue += paths;
    m_total = idle ? paths.size() : m_total + paths.size();
    if (idle) {
        m_results = QJsonArray();
        addNext();
    }
}

void DataPage::addNext() {
    QJsonObject b;
    b["path"] = m_queue.first();
    b["collection"] = m_set;
    if (m_total > 3) emit say(tr("Copying %1 of %2").arg(m_total - m_queue.size() + 1).arg(m_total));
    auto next = [this]() {
        if (!m_queue.isEmpty()) m_queue.removeFirst();
        if (!m_queue.isEmpty()) { addNext(); return; }
        int ok = 0, dup = 0;
        QStringList bad;
        for (const QJsonValue &x : m_results) {
            const QJsonObject o = x.toObject();
            if (o["ok"].toBool()) ++ok;
            else if (o["duplicate"].toBool()) ++dup;
            else bad << QString("%1 (%2)").arg(o["name"].toString(), o["error"].toString());
        }
        QStringList out;
        if (ok) out << tr("%1 added").arg(ui::count(ok, "file"));
        if (dup) out << tr("%1 already there").arg(dup);
        if (!bad.isEmpty()) out << tr("%1 skipped: %2").arg(bad.size()).arg(QStringList(bad.mid(0, 3)).join("; "));
        emit say(out.join(". "));
        refresh();
    };
    const QString path = m_queue.first();
    m_api->post("/documents/path", b, this, [=](const QJsonValue &v) {
        for (const QJsonValue &x : v.toObject()["results"].toArray()) m_results << x;
        next();
    }, [=](const QString &t) {
        QJsonObject o;
        o["name"] = QFileInfo(path).fileName();
        o["error"] = t;
        m_results << o;
        next();
    });
}

void DataPage::showDocument(const QJsonObject &d) {
    const int id = d["id"].toInt();
    m_api->get(QString("/documents/%1/chunks?limit=200").arg(id), this, [=](const QJsonValue &v) {
        QDialog dlg(this);
        dlg.setWindowTitle(d["name"].toString());
        dlg.resize(760, 620);
        QVBoxLayout *l = new QVBoxLayout(&dlg);
        const int total = v.toObject()["total"].toInt();
        QString head = tr("This is the text that SuperRAG read from the file.");
        if (total > 200) head += " " + tr("The first 200 of %1 passages are shown.").arg(ui::number(total));
        if (!d["warnings"].toString().isEmpty()) head += "\n" + d["warnings"].toString();
        if (!d["error"].toString().isEmpty()) head = d["error"].toString();
        l->addWidget(ui::soft(head));
        QStringList parts;
        for (const QJsonValue &x : v.toObject()["items"].toArray()) {
            const QJsonObject c = x.toObject();
            QStringList w;
            if (!c["place"].toString().isEmpty()) w << c["place"].toString();
            if (c["ocr"].toInt()) w << tr("read with OCR");
            parts << (w.isEmpty() ? QString() : "[" + w.join(", ") + "]\n") + c["text"].toString();
        }
        QPlainTextEdit *t = new QPlainTextEdit(parts.join("\n\n"));
        t->setReadOnly(true);
        l->addWidget(t, 1);
        QHBoxLayout *h = new QHBoxLayout;
        QPushButton *open = ui::button(tr("Open the original file")), *close = ui::button(tr("Close"), "main");
        const QUrl url = m_api->url(QString("/documents/%1/file").arg(id));
        connect(open, &QPushButton::clicked, this, [url]() { QDesktopServices::openUrl(url); });
        connect(close, &QPushButton::clicked, &dlg, &QDialog::accept);
        h->addStretch();
        h->addWidget(open);
        h->addWidget(close);
        l->addLayout(h);
        dlg.exec();
    });
}

void DataPage::testSearch() {
    const QString q = QInputDialog::getText(this, tr("Test search"), tr("Question")).trimmed();
    if (q.isEmpty()) return;
    emit say(tr("Searching"));
    QJsonObject b;
    b["question"] = q;
    if (m_set) b["collections"] = QJsonArray() << m_set;
    m_api->post("/search", b, this, [this](const QJsonValue &v) {
        QStringList parts;
        for (const QJsonValue &x : v.toArray()) {
            const QJsonObject o = x.toObject();
            parts << QString("%1, %2 (%3 %4)\n%5").arg(o["doc"].toString(), o["place"].toString(), tr("relevance"), QString::number(o["score"].toDouble(), 'f', 2), o["text"].toString());
        }
        QDialog dlg(this);
        dlg.setWindowTitle(tr("Passages found"));
        dlg.resize(720, 560);
        QVBoxLayout *l = new QVBoxLayout(&dlg);
        QPlainTextEdit *t = new QPlainTextEdit(parts.isEmpty() ? tr("Nothing was found.") : parts.join("\n\n"));
        t->setReadOnly(true);
        l->addWidget(t);
        dlg.exec();
    });
}
