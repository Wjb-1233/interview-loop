from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import not_found
from app.db.models import Favorite, Scene
from app.features.scenes.schemas import SceneView

# 分类 → 岗位能力（键名必须与 taxonomy.SceneCategory 完全一致，否则会静默退到默认值）
COMPETENCY_BY_CATEGORY = {
    "HR 初面": "求职动机与稳定性",
    "HRBP/HR 终面": "求职动机与稳定性",
    "技术一面": "技术深度",
    "技术二面 / 复面": "技术深度",
    "交叉面 / 总监面": "协作与影响力",
    "大老板 / 高管终面": "协作与影响力",
    "基础能力提升": "表达基本功",
}


# 历史数据的分类可能写成「技术二面/复面」（无空格），比对前统一去掉斜杠两侧空白
def _category_key(category: str | None) -> str:
    return (category or "").replace(" / ", "/")


# 归一后的查表，避免两种写法各查一次
_COMPETENCY_BY_KEY = {_category_key(key): value for key, value in COMPETENCY_BY_CATEGORY.items()}


# 取场景自带的能力标签，缺失时按分类映射，最后退回通用值
def competency_of(scene: Scene) -> str:
    return scene.competency or _COMPETENCY_BY_KEY.get(_category_key(scene.category), "沟通表达")


def _with_competency(scene: Scene) -> Scene:
    """老数据没有 competency 时按分类兜底，保证前端永远拿得到能力标签。"""
    if not scene.competency:
        scene.competency = competency_of(scene)
    return scene


async def get_scene(session: AsyncSession, scene_id: str, user_id: str | None = None) -> Scene:
    """按 id 取场景；非 public 场景只有 owner 能取，一律 404，避免用状态码枚举存在性。

    未传 user_id 的调用方按匿名处理，只能拿到 public 场景（fail-closed）。
    """
    # 先按主键取，再统一校验存在性与启用状态
    scene = await session.get(Scene, scene_id)
    # 不存在与已停用返回同一个 404，不给枚举线索
    if scene is None or not scene.active:
        raise not_found("场景")
    # 私有场景只有 owner 可见；user_id 为 None 时按匿名处理（fail-closed）
    if scene.visibility != "public" and scene.owner_id != user_id:
        raise not_found("场景")
    return scene


# 收藏列表：内连接收藏表，只取启用中的场景
async def list_favorites(session: AsyncSession, user_id: str) -> list[SceneView]:
    scenes = (
        await session.scalars(
            # join 收藏表即可只命中当前用户收藏过的场景
            select(Scene).join(Favorite, Favorite.scene_id == Scene.id)
            # 只查启用中的场景，按创建时间倒序
            .where(Favorite.user_id == user_id, Scene.active.is_(True))
            .order_by(Scene.created_at.desc())
        )
    ).all()
    # 列表项直接标 favorite=True，并标记是否本人创建
    return [SceneView.model_validate(_with_competency(scene)).model_copy(update={"favorite": True, "mine": scene.owner_id == user_id}) for scene in scenes]


# 场景列表查询：可见性过滤 + 多条件筛选 + 分页
async def list_scenes(
    session: AsyncSession,
    user_id: str,
    category: str | None,
    industry: str | None,
    position: str | None,
    difficulty: str | None,
    query: str | None,
    page: int,
    size: int,
) -> list[SceneView]:
    # 左连接只为当前用户匹配收藏，一次查询同时拿到收藏状态
    favorite_match = and_(Favorite.scene_id == Scene.id, Favorite.user_id == user_id)
    # 可见性收口：只出启用中的 public 场景或本人的私有场景
    statement = (
        select(Scene, Favorite.user_id.is_not(None).label("favorite"))
        .outerjoin(Favorite, favorite_match)
        .where(Scene.active.is_(True), or_(Scene.visibility == 'public', Scene.owner_id == user_id))
    )
    # 以下筛选条件都可选，传了才拼进 SQL
    if category:
        statement = statement.where(Scene.category == category)
    if industry:
        statement = statement.where(Scene.industry == industry)
    if position:
        statement = statement.where(Scene.position == position)
    if difficulty:
        statement = statement.where(Scene.difficulty == difficulty)
    # 关键字统一转小写做模糊匹配，覆盖标题/背景/行业/岗位/角色名
    if query:
        # 两侧加通配符，等价于 LIKE %x%
        term = f"%{query.lower()}%"
        statement = statement.where(
            or_(
                func.lower(Scene.title).like(term),
                func.lower(Scene.background).like(term),
                func.lower(Scene.industry).like(term),
                func.lower(Scene.position).like(term),
                func.lower(Scene.role_name).like(term),
            )
        )
    # 先按分类聚合再按时间排，分页下推到数据库
    rows = (
        await session.execute(
            statement.order_by(Scene.category, Scene.created_at).offset(page * size).limit(size)
        )
    ).all()
    # 逐行补能力标签，并把收藏与归属状态写进视图
    return [
        SceneView.model_validate(_with_competency(scene)).model_copy(update={"favorite": favorite, "mine": scene.owner_id == user_id})
        for scene, favorite in rows
    ]


# 收藏切换：先校验场景可见性，再按 (user, scene) 复合主键增删
async def toggle_favorite(session: AsyncSession, user_id: str, scene_id: str) -> bool:
    # 不可见的场景不允许收藏，直接 404
    await get_scene(session, scene_id, user_id)
    # 复合主键：一个用户对一个场景只有一条收藏记录
    key = {"user_id": user_id, "scene_id": scene_id}
    # 先查是否已收藏，决定走删除还是新增
    favorite = await session.get(Favorite, key)
    if favorite:
        await session.delete(favorite)
        result = False
    else:
        session.add(Favorite(**key))
        result = True
    # 一次提交完成切换，避免中途失败留下半状态
    await session.commit()
    return result

