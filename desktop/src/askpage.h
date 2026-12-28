#ifndef ASKPAGE_H
#define ASKPAGE_H

#include <QComboBox>
#include <QListWidget>
#include <QPlainTextEdit>
#include <QPointer>
#include <QTextBrowser>

#include "mainwindow.h"

// Text area that is as tall as its text, so that only the conversation scrolls.
class AnswerView : public QTextBrowser {
    Q_OBJECT
public:
    explicit AnswerView(QWidget *parent = nullptr);
    void setMarkdown(const QString &text);
    void setContent(const QString &html);
protected:
    void resizeEvent(QResizeEvent *e) override;
    void wheelEvent(QWheelEvent *e) override { e->ignore(); }
private:
    void fit();
};

class AskPage : public Page {
    Q_OBJECT
public:
    explicit AskPage(Api *api);
    void opened() override;
    void status(const QJsonObject &s) override;
protected:
    bool eventFilter(QObject *o, QEvent *e) override;
private:
    struct Answer {
        QJsonObject data;
        QString text;
        AnswerView *view = nullptr;
        QLabel *state = nullptr;
        QWidget *box = nullptr;
    };
    void loadChats();
    void openChat(int id);
    void newChat();
    void send();
    void stop();
    void event(const QJsonObject &e);
    void end(const QString &error);
    void addQuestion(const QString &text);
    Answer *addAnswer();
    void complete(Answer *a);
    void showSources(const QJsonObject &message, int highlight);
    void rate(Answer *a, int value, const QString &correction = QString());
    void toBottom();
    void showEmpty();

    QListWidget *m_chats;
    QVBoxLayout *m_log, *m_sourceList;
    QScrollArea *m_scroll;
    QFrame *m_sources;
    QScrollArea *m_sourceScroll;
    QPlainTextEdit *m_input;
    QComboBox *m_set;
    QPushButton *m_send;
    QLabel *m_empty = nullptr;
    QList<Answer *> m_answers;
    Answer *m_live = nullptr;
    QPointer<QNetworkReply> m_reply;
    QTimer m_paint;
    QString m_token;
    QJsonObject m_status;
    int m_chat = 0;
};

#endif
