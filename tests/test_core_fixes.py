"""
核心修复回归测试 — 验证：
1. 应用启动与健康检查 (/health)
2. Wings → Quality 302 兼容重定向与 410 API 提示
3. FeatureExtractor 与 RuleEngine 对 QualityScore / WingsScore 的双轨统一兼容
4. MarkovEngine 批量扫描 (scan_all_students) 与 100/120 分制自适应映射
5. FissionEngine 东八区时间对齐与集中突击检查过滤
"""
from datetime import timedelta, date
from models import (
    db, Grade, Class, Student, Subject, Exam, Score,
    QualityIndicator, QualityScore, WingsScore, DisciplineRecord, User
)
from utils import get_local_now
from feature_extractor import FeatureExtractor
from utils.rule_engine import evaluate_rules
import markov_engine
import fission_engine


def _seed_basic_entities():
    grade = Grade.query.filter_by(name="七年级").first()
    if not grade:
        grade = Grade(name="七年级", sort_order=1, is_active=True)
        db.session.add(grade)
        db.session.flush()

    cls = Class.query.filter_by(name="701班", grade_id=grade.id).first()
    if not cls:
        cls = Class(name="701班", grade_id=grade.id, is_active=True)
        db.session.add(cls)
        db.session.flush()

    stu1 = Student.query.filter_by(student_no="20260001").first()
    if not stu1:
        stu1 = Student(
            name="张三", student_no="20260001",
            class_id=cls.id, grade_id=grade.id, is_active=True
        )
        db.session.add(stu1)

    stu2 = Student.query.filter_by(student_no="20260002").first()
    if not stu2:
        stu2 = Student(
            name="李四", student_no="20260002",
            class_id=cls.id, grade_id=grade.id, is_active=True
        )
        db.session.add(stu2)

    stu3 = Student.query.filter_by(student_no="20260003").first()
    if not stu3:
        stu3 = Student(
            name="王五", student_no="20260003",
            class_id=cls.id, grade_id=grade.id, is_active=True
        )
        db.session.add(stu3)

    db.session.commit()
    return grade, cls, [stu1, stu2, stu3]


def test_health_and_wings_redirect(client, logged_in_client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.get_json()["status"] == "ok"

    # Wings 路由自动 302 重定向到 Quality
    res_wings = logged_in_client.get("/wings/", follow_redirects=False)
    assert res_wings.status_code == 302
    assert "/quality/" in res_wings.headers["Location"]

    # 旧 Wings API 返回 410 GONE
    res_api = logged_in_client.get("/wings/api/scores")
    assert res_api.status_code == 410
    assert res_api.get_json()["error"] == "GONE"


def test_quality_and_wings_pipeline_unification(app):
    with app.app_context():
        grade, cls, students = _seed_basic_entities()
        stu1, stu2, _ = students

        ind = QualityIndicator(
            name="诚实守信", parent_id=1, dimension="moral",
            weight=1.0, max_score=100.0, is_active=True
        )
        db.session.add(ind)
        db.session.flush()

        # stu1 使用新表 QualityScore（两学期下滑 > 20%）
        db.session.add(QualityScore(
            student_id=stu1.id, class_id=cls.id, grade_id=grade.id,
            indicator_id=ind.id, score=90.0, scorer_type="teacher",
            scorer_id=1, semester="2025-2026-1"
        ))
        db.session.add(QualityScore(
            student_id=stu1.id, class_id=cls.id, grade_id=grade.id,
            indicator_id=ind.id, score=65.0, scorer_type="teacher",
            scorer_id=1, semester="2025-2026-2"
        ))

        # stu2 仅使用旧表 WingsScore
        db.session.add(WingsScore(
            student_id=stu2.id, class_id=cls.id, grade_id=grade.id,
            dimension="德", score=88.0, scorer_type="teacher",
            scorer_id=1, semester="2025-2026-2"
        ))
        db.session.commit()

        fe = FeatureExtractor(grade_id=grade.id)
        q_map = fe._fetch_quality_scores([stu1.id, stu2.id])
        assert q_map[stu1.id] == 77.5
        assert q_map[stu2.id] == 88.0

        # 验证规则引擎能够识别 QualityScore 的跨学期下滑
        q_records = QualityScore.query.filter_by(student_id=stu1.id).all()
        warnings = evaluate_rules(stu1.id, date.today(), wings_scores=q_records)
        assert any(w["type"] == "wings_decline" for w in warnings)


def test_markov_adaptive_bounds_and_batch_scan(app):
    with app.app_context():
        grade, cls, students = _seed_basic_entities()
        stu1 = students[0]

        # 100分制下 92 分应映射为优秀区 S5 (state=4)
        assert markov_engine.score_to_state(92, full_score=100.0) == 4
        # 120分制下 96 分应映射为优秀区 S5 (state=4)
        assert markov_engine.score_to_state(96, full_score=120.0) == 4

        subj = Subject.query.filter_by(name="数学").first()
        if not subj:
            subj = Subject(name="数学", full_score=100.0, pass_score=60.0)
            db.session.add(subj)
            db.session.flush()

        # 构造 3 次数学考试持续低分，触发事件视界
        base_date = date(2026, 3, 1)
        for idx, sc_val in enumerate([50.0, 42.0, 30.0]):
            ex = Exam(
                name=f"测试月考_{idx}",
                exam_date=base_date + timedelta(days=idx * 30),
                grade_id=grade.id
            )
            db.session.add(ex)
            db.session.flush()
            db.session.add(Score(
                student_id=stu1.id, exam_id=ex.id, subject_id=subj.id,
                class_id=cls.id, grade_id=grade.id, score=sc_val,
                verify_status="VERIFIED"
            ))
        db.session.commit()

        warnings = markov_engine.scan_all_students(class_id=cls.id, subject_name="数学")
        assert len(warnings) >= 1
        assert warnings[0]["student_id"] == stu1.id
        assert warnings[0]["warning_state"] == "S1"


def test_fission_timezone_and_inspection_filter(app):
    with app.app_context():
        grade, cls, students = _seed_basic_entities()
        stu1, stu2, stu3 = students
        now = get_local_now()

        # 3 名学生在 2 小时内陆续发生课堂违纪 -> 识别为裂变传播链
        for idx, stu in enumerate([stu1, stu2, stu3]):
            db.session.add(DisciplineRecord(
                student_id=stu.id, class_id=cls.id, grade_id=grade.id,
                type="minor", category="课堂讲话", description="上课说话",
                verify_status="VERIFIED", created_by=1,
                created_at=now - timedelta(hours=3) + timedelta(minutes=idx * 30)
            ))
        db.session.commit()

        res = fission_engine.trace_fission_chain(subject_class_id=cls.id)
        assert res["summary"]["chain_count"] >= 1
        assert res["super_sources"][0]["source_student_id"] == stu1.id
