#ifndef MODELSPAGE_H
#define MODELSPAGE_H

#include "mainwindow.h"

class ModelsPage : public Page {
    Q_OBJECT
public:
    explicit ModelsPage(Api *api);
    void opened() override;
private:
    void build(const QJsonObject &hw, const QJsonObject &models, const QJsonArray &settings);
    void choose(const QString &key, const QJsonValue &value);
    QVBoxLayout *m_body;
};

#endif
