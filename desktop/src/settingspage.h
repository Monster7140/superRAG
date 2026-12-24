#ifndef SETTINGSPAGE_H
#define SETTINGSPAGE_H

#include "mainwindow.h"

class SettingsPage : public Page {
    Q_OBJECT
public:
    explicit SettingsPage(Api *api);
    void opened() override;
    bool canLeave() override;
private:
    void build(const QJsonArray &settings, const QJsonObject &models, const QString &file);
    void change(const QString &key, const QJsonValue &value);
    void save();
    QVBoxLayout *m_body;
    QFrame *m_bar;
    QJsonObject m_changes;
};

#endif
