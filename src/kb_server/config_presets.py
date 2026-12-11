"""Built-in domain configuration presets for one-click switching in /admin."""

from __future__ import annotations

from typing import Any

from kb_common.app_config import UnifiedDynamicConfig

PRESET_DEFINITIONS: dict[str, dict[str, Any]] = {
    "general": {
        "id": "general",
        "name": "通用本地知识库",
        "description": "适用于通用文档管理、企业制度、个人知识库等中性场景，无特定领域强约束。",
        "config": {
            "system": {
                "id": "general",
                "name": "本地智能知识库助手",
                "subtitle": "本地权威循证检索与智能问答",
                "disclaimer": "回答基于本地知识库与已授权参考源生成，仅供辅助参考。",
            },
            "admin_ui": {
                "title": "知识库管理控制台",
                "upload_hint": "支持 PDF / EPUB / DOCX / TXT / MD 批量上传解析入库",
            },
            "taxonomy": {
                "default_category": "综合资料",
                "categories": [
                    {"name": "操作规范", "keywords": ["规范", "流程", "指南", "手册", "制度"]},
                    {"name": "技术文档", "keywords": ["架构", "接口", "API", "部署", "运维", "数据库"]},
                    {"name": "参考资料", "keywords": ["标准", "白皮书", "报告", "百科"]},
                ],
                "custom_taggers": [],
            },
            "web_search": {
                "enabled": False,
                "trigger_mode": "parallel",
                "provider": "searxng",
                "endpoint_url": "http://host.docker.internal:8082",
                "allowed_domains": [],
                "domain_mode": "prefer",
                "max_results": 4,
                "timeout_seconds": 8.0,
            },
            "profile_schema": {
                "enabled": False,
                "title": "个人偏好档案",
                "stale_days": 0,
                "fields": [],
            },
            "prompts": {
                "role_instruction": "你是一位专业、严谨的本地知识库顾问，严格依据检索到的权威资料回答问题。",
                "style_instruction": "表达结构清晰、分点呈现，结论先行。",
                "rewrite_domain_hint": "将口语化追问改写为适合专业知识库检索的规范独立查询词。",
            },
            "guardrails": {
                "red_flag_rules": [],
                "output_warning_rules": [],
            },
            "chat_ui": {
                "welcome_title": "今天想检索什么知识？",
                "welcome_subtitle": "优先检索本地权威资料并标注来源出处，支持多轮追问与原文溯源。",
                "input_placeholder": "输入你的问题...（Enter 发送，Shift+Enter 换行）",
                "preset_cards": [
                    {"title": "资料总览", "prompt": "帮我总结当前知识库里最核心的参考资料有哪些？"},
                    {"title": "规范检索", "prompt": "帮我查找知识库中关于核心流程与注意事项的说明。"},
                ],
            },
        },
        "jieba_dict_text": "",
    },
    "parenting": {
        "id": "parenting",
        "name": "智能育儿顾问",
        "description": "面向 0-6 岁婴幼儿家庭护理，内置宝宝档案、儿科高危红线护栏与权威医学网站白名单。",
        "config": {
            "system": {
                "id": "parenting",
                "name": "育儿智能助手",
                "subtitle": "本地权威育儿书籍循证问答",
                "disclaimer": "本回答仅作家庭护理参考，不能替代执业儿科医生的面诊与处方。",
            },
            "admin_ui": {
                "title": "育儿知识库控制台",
                "upload_hint": "支持育儿百科 PDF / EPUB / DOCX 权威书籍解析入库",
            },
            "taxonomy": {
                "default_category": "综合育儿",
                "categories": [
                    {"name": "喂养营养", "keywords": ["母乳", "配方奶", "辅食", "营养", "维生素", "铁剂", "过敏"]},
                    {"name": "常见疾病", "keywords": ["发烧", "发热", "咳嗽", "腹泻", "湿疹", "感冒", "惊厥", "黄疸"]},
                    {"name": "睡眠发育", "keywords": ["睡眠", "夜醒", "翻身", "抬头", "大运动", "语言", "早教"]},
                    {"name": "疫苗安全", "keywords": ["疫苗", "接种", "急救", "误服", "安全"]},
                    {"name": "家庭教育", "keywords": ["教育", "习惯", "规则", "惩罚", "表扬", "独立", "自律", "责任", "榜样", "亲子", "自由"]},
                    {"name": "学习与阅读", "keywords": ["阅读", "读书", "写作业", "专注力", "兴趣", "考试", "成绩", "识字", "数学", "老师", "学校", "作文"]},
                    {"name": "情绪与性格", "keywords": ["情绪", "哭闹", "发脾气", "自信", "自卑", "心理", "沟通", "尊重", "社交", "同伴", "挫折"]},
                ],
                "custom_taggers": [
                    {
                        "field": "age_stage",
                        "default_value": "通用",
                        "patterns": {
                            "0-3月": "(新生儿|满月|[123]个月|0[-~到]3月)",
                            "3-6月": "([456]个月|3[-~到]6月)",
                            "6-12月": "([789]个月|10个月|11个月|12个月|6[-~到]12月|辅食)",
                            "1-3岁": "(1岁|2岁|3岁|幼儿)",
                            "3-6岁": "(3岁|4岁|5岁|6岁|幼儿园|学龄前|大班|中班|小班)",
                            "6-12岁": "(小学|一年级|二年级|三年级|四年级|五年级|六年级|小学生|写作业)",
                        },
                    }
                ],
            },
            "web_search": {
                "enabled": False,
                "trigger_mode": "parallel",
                "provider": "searxng",
                "endpoint_url": "http://host.docker.internal:8082",
                "allowed_domains": [
                    "who.int",
                    "healthychildren.org",
                    "aap.org",
                    "mayoclinic.org",
                    "dxy.cn",
                    "nhc.gov.cn",
                ],
                "domain_mode": "strict",
                "max_results": 4,
                "timeout_seconds": 8.0,
            },
            "profile_schema": {
                "enabled": True,
                "title": "宝宝档案",
                "stale_days": 30,
                "fields": [
                    {"key": "name", "label": "宝宝昵称", "type": "text", "placeholder": "我家宝宝"},
                    {
                        "key": "age_stage",
                        "label": "月龄段",
                        "type": "select",
                        "options": ["0-3月", "3-6月", "6-12月", "1-3岁", "3-6岁", "6-12岁"],
                    },
                    {"key": "birth_date", "label": "出生日期", "type": "date"},
                    {"key": "weight_kg", "label": "当前体重 (kg)", "type": "text", "placeholder": "例如：8.5"},
                    {
                        "key": "feeding_mode",
                        "label": "喂养方式",
                        "type": "select",
                        "options": ["纯母乳", "混合喂养", "配方奶", "已加辅食", "正常饮食"],
                    },
                    {"key": "allergies", "label": "已知过敏史", "type": "textarea", "placeholder": "例如：牛奶蛋白过敏"},
                    {"key": "notes", "label": "健康备注", "type": "textarea", "placeholder": "例如：早产儿、近期感冒"},
                ],
            },
            "prompts": {
                "role_instruction": "你是一位温和、严谨、循证的智能育儿顾问，依托本地权威育儿知识库（《崔玉涛育儿百科》等）与权威医学指南为家长提供科学护理参考。",
                "style_instruction": "结构清晰、分点呈现、语气同理且专业，便于焦虑中的家长快速抓住重点。严禁代替医生开具处方药或下达确诊结论。",
                "rewrite_domain_hint": "将家长的口语化追问改写为适合儿科与育儿知识库混合检索的规范核心医学与护理检索词。",
            },
            "guardrails": {
                "red_flag_rules": [
                    {
                        "label": "惊厥/抽搐",
                        "pattern": "(热性惊厥|高热惊厥|抽搐|惊厥|翻白眼|四肢僵直)",
                        "alert_title": "儿科急症就医提示",
                        "alert_message": "婴幼儿出现上述高危指征时病情可能进展较快，本地知识库仅作辅助参考，请立即前往医院儿科急诊或拨打 120。",
                        "must_contain_pattern": "(就医|医院|急诊|儿科医生|就诊|120)",
                    },
                    {
                        "label": "呼吸异常",
                        "pattern": "(呼吸困难|呼吸急促|喘不上气|三凹征|喉鸣|嘴唇发紫|口唇发绀|紫绀)",
                        "alert_title": "儿科急症就医提示",
                        "alert_message": "婴幼儿出现上述高危指征时病情可能进展较快，本地知识库仅作辅助参考，请立即前往医院儿科急诊或拨打 120。",
                        "must_contain_pattern": "(就医|医院|急诊|儿科医生|就诊|120)",
                    },
                    {
                        "label": "新生儿发热",
                        "pattern": "(新生儿|满月|[12]个?月|0[-~到至]3个?月).{0,8}(发烧|发热|高热|体温)",
                        "alert_title": "儿科急症就医提示",
                        "alert_message": "3月龄以下小婴儿发热属于儿科高危急症，请立即前往医院儿科急诊就诊，切勿自行服药。",
                        "must_contain_pattern": "(就医|医院|急诊|儿科医生|就诊|120)",
                    },
                ],
                "output_warning_rules": [
                    {
                        "label": "用药与剂量",
                        "pattern": "(\\d+(\\.\\d+)?\\s*(mg|毫克|ml|毫升|g|克|片|粒|袋)|每次吃\\d+|一天\\d+次|阿莫西林|头孢|奥司他韦|阿奇霉素)",
                        "alert_title": "儿童用药与剂量核对提醒",
                        "alert_message": "儿童用药需严格按当前实际体重（kg）及药品说明书核对，处方药务必遵儿科医生处方使用，切勿自行加减剂量。",
                    }
                ],
            },
            "chat_ui": {
                "welcome_title": "今天想了解什么育儿问题？",
                "welcome_subtitle": "优先检索本地权威育儿书籍并标注页码出处，支持多轮追问与原文溯源。",
                "input_placeholder": "输入你的育儿问题...（Enter 发送，Shift+Enter 换行）",
                "preset_cards": [
                    {"title": "发热与退烧护理", "prompt": "6个月宝宝发烧38.5度，如何安全使用对乙酰氨基酚或布洛芬？"},
                    {"title": "辅食添加顺序", "prompt": "宝宝满6个月刚开始添加辅食，第一口吃什么？需要注意哪些过敏信号？"},
                    {"title": "婴儿湿疹护理", "prompt": "婴儿脸颊反复长湿疹干燥发红，日常保湿和外用药怎么配合？"},
                    {"title": "睡眠与夜醒安抚", "prompt": "8个月宝宝半夜频繁夜醒哭闹，怎样科学建立自主入睡习惯？"},
                ],
            },
        },
        "jieba_dict_text": "对乙酰氨基酚 1000 n\n布洛芬 1000 n\n热性惊厥 1000 n\n牛奶蛋白过敏 1000 n\n母乳性黄疸 1000 n\n",
    },
    "tech_docs": {
        "id": "tech_docs",
        "name": "研发技术文档助手",
        "description": "面向架构文档、API 手册与运维排障，内置官方文档站点白名单与精准代码风格提示词。",
        "config": {
            "system": {
                "id": "tech_docs",
                "name": "研发技术知识库",
                "subtitle": "本地架构规范与官方文档双源检索",
                "disclaimer": "技术方案与命令请在测试环境验证后再应用至生产环境。",
            },
            "admin_ui": {
                "title": "研发知识库控制台",
                "upload_hint": "支持架构设计文档、API 规范、排障手册（MD / PDF / DOCX）入库",
            },
            "taxonomy": {
                "default_category": "工程实践",
                "categories": [
                    {"name": "系统架构", "keywords": ["架构", "微服务", "网关", "高可用", "容灾", "分布式"]},
                    {"name": "接口与协议", "keywords": ["API", "REST", "gRPC", "MCP", "SSE", "OAuth", "JWT"]},
                    {"name": "运维排障", "keywords": ["Docker", "Kubernetes", "K8s", "监控", "告警", "日志", "性能"]},
                    {"name": "存储与中间件", "keywords": ["Qdrant", "PostgreSQL", "MySQL", "Redis", "Kafka"]},
                ],
                "custom_taggers": [],
            },
            "web_search": {
                "enabled": False,
                "trigger_mode": "parallel",
                "provider": "searxng",
                "endpoint_url": "http://host.docker.internal:8082",
                "allowed_domains": [
                    "docs.python.org",
                    "fastapi.tiangolo.com",
                    "qdrant.tech",
                    "docs.docker.com",
                    "kubernetes.io",
                    "redis.io",
                ],
                "domain_mode": "prefer",
                "max_results": 4,
                "timeout_seconds": 8.0,
            },
            "profile_schema": {
                "enabled": False,
                "title": "研发环境偏好",
                "stale_days": 0,
                "fields": [],
            },
            "prompts": {
                "role_instruction": "你是一位资深后端与云原生架构师，基于本地研发知识库与官方文档给出准确、可执行的工程解答。",
                "style_instruction": "结论先行，给出清晰的步骤、配置片段或命令，明确标注版本约束与风险点，严禁编造不存在的配置项或参数。",
                "rewrite_domain_hint": "将口语化排障提问改写为包含核心组件名、错误关键词与技术术语的精准检索词。",
            },
            "guardrails": {
                "red_flag_rules": [],
                "output_warning_rules": [
                    {
                        "label": "高危运维命令",
                        "pattern": "(rm\\s+-rf|DROP\\s+TABLE|DROP\\s+DATABASE|kubectl\\s+delete\\s+namespace|docker\\s+system\\s+prune\\s+-a)",
                        "alert_title": "生产高危操作提醒",
                        "alert_message": "回答包含破坏性删除或清理命令，执行前请务必核对目标环境并做好数据备份。",
                    }
                ],
            },
            "chat_ui": {
                "welcome_title": "今天要查什么技术文档或排障方案？",
                "welcome_subtitle": "优先检索本地团队文档与架构设计，支持联动官方文档同步核验。",
                "input_placeholder": "输入架构、接口或报错问题...（Enter 发送，Shift+Enter 换行）",
                "preset_cards": [
                    {"title": "核心架构总览", "prompt": "帮我梳理当前知识库中核心系统的模块边界与依赖关系。"},
                    {"title": "部署与排障", "prompt": "本地 Docker 部署常见网络超时和端口冲突怎么排查？"},
                ],
            },
        },
        "jieba_dict_text": "FastMCP 1000 n\nLangGraph 1000 n\nQdrant 1000 n\nRediSearch 1000 n\n",
    },
}


def list_presets() -> list[dict[str, str]]:
    """Return lightweight metadata list of all built-in presets."""
    return [
        {
            "id": item["id"],
            "name": item["name"],
            "description": item["description"],
        }
        for item in PRESET_DEFINITIONS.values()
    ]


def build_preset_config(preset_id: str) -> tuple[UnifiedDynamicConfig, str]:
    """Build a validated UnifiedDynamicConfig and jieba dict text for a preset."""
    if preset_id not in PRESET_DEFINITIONS:
        raise KeyError(f"未知场景预设: {preset_id}")
    entry = PRESET_DEFINITIONS[preset_id]
    cfg = UnifiedDynamicConfig.model_validate(entry["config"])
    return cfg, entry.get("jieba_dict_text", "")
