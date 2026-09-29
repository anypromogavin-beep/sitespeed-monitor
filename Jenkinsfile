// sitespeed.io 定时测速 Pipeline
// 前提:
//   1. 本目录文件放进 Git 仓库，Jenkins 任务选 "Pipeline script from SCM"
//   2. Windows agent 已装 Docker Desktop，且 agent 以已登录的普通用户身份运行(不能是 Local System)
//   3. Jenkins 插件: Pipeline、HTML Publisher、JUnit
// 结果判定:
//   预算全部通过 -> SUCCESS；预算不达标 -> UNSTABLE(黄)；执行失败 -> FAILURE(红)

pipeline {
    agent { label 'windows-docker' }   // 改成你们装了 Docker 的 agent 标签

    triggers {
        cron('H * * * *')              // 每小时一次；每天早上 8 点可改为 'H 8 * * *'
    }

    options {
        buildDiscarder(logRotator(numToKeepStr: '500', artifactNumToKeepStr: '100'))
        timeout(time: 90, unit: 'MINUTES')
        disableConcurrentBuilds()
        timestamps()
    }

    parameters {
        string(name: 'URL_FILE', defaultValue: 'urls.txt', description: '要测的 URL 列表文件')
        choice(name: 'VIEW', choices: ['All', 'First', 'Repeat'], description: 'All=First View 和 Repeat View 都测')
        booleanParam(name: 'GRAPHITE', defaultValue: false, description: '是否同时写入 Graphite/Grafana 趋势看板')
    }

    environment {
        REPORT = "jenkins-${env.BUILD_NUMBER}"
    }

    stages {
        stage('测速') {
            steps {
                script {
                    def graphite = params.GRAPHITE ? '-Graphite' : ''
                    def code = powershell(returnStatus: true, script: """
                        .\\run.ps1 -View '${params.VIEW}' -UrlFile '${params.URL_FILE}' -ReportName '${env.REPORT}' -KeepDays 3 ${graphite} -ExtraArgs '--budget.output','junit'
                        exit \$LASTEXITCODE
                    """)

                    if (code != 0) {
                        if (fileExists("results/${env.REPORT}/first-view/index.html") ||
                            fileExists("results/${env.REPORT}/repeat-view/index.html")) {
                            unstable("性能预算不达标，详见 Sitespeed 报告")
                        } else {
                            error("测速执行失败，退出码 ${code}，请查看控制台日志")
                        }
                    }
                }
            }
        }
    }

    post {
        always {
            junit(allowEmptyResults: true, testResults: "results/${env.REPORT}/**/junit.xml")
            archiveArtifacts(artifacts: "results/${env.REPORT}/**", allowEmptyArchive: true)
            publishHTML(target: [
                reportDir            : "results/${env.REPORT}",
                reportFiles          : 'first-view/index.html, repeat-view/index.html',
                reportTitles         : 'First View, Repeat View',
                reportName           : 'Sitespeed 报告',
                keepAll              : true,
                alwaysLinkToLastBuild: true,
                allowMissing         : true
            ])
        }
    }
}
