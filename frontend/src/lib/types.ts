import type { TrainingDelivery } from './contracts/trainingMetadata'

// 后端统一响应包装：业务数据在 data 里，meta 只带时间戳（用于排查缓存与时钟问题）。
// 出错走 HTTP 状态码 + { detail, errors }，不套这层（见 lib/api.ts 的 errorMessage）。
export interface ApiEnvelope<T> {
  data: T
  meta: { timestamp: string }
}

// 登录态用户；role 决定前端是否放行管理端路由，emailVerified 影响部分功能的前置提示。
export interface User {
  createdAt?: string
  id: string
  email: string
  displayName: string
  role: 'STUDENT' | 'ADMIN'
  bio: string | null
  avatar: string | null
  emailVerified?: boolean
}

// 场景 = 一场模拟面试的题面。category/industry/position/difficulty 是列表页四级筛选用的字段，
// background/goal 会写进面试官人设，questionBank 是后端出题的题库，openingLine 是开场提问。
export interface Scene {
  id: string
  category: string
  title: string
  industry: string
  position: string
  roleName: string
  difficulty: string
  background: string
  goal: string
  tags: string[]
  openingLine: string
  competency?: string | null
  questionBank?: Array<{ text?: string; dimension?: string | null } | string>
  mine?: boolean
  source?: string
  visibility?: string
  favorite: boolean
}

// 单条对话。speaker 区分 AI 提问与用户回答；flags 是表达/内容提醒，只用于展示，不直接进分数。
export interface TrainingMessage {
  id: string
  roundNo: number
  speaker: 'USER' | 'AI'
  content: string
  flagged: boolean
  flags: readonly string[]
  createdAt: string
}

// 一场训练会话。status/stage 由后端状态机维护，前端只读展示；currentRound 与 maxRounds 决定还能答几轮。
export interface TrainingSession {
// 评分口径：purpose=TRANSFER 表示这是训练计划之后的迁移测试（不计入常规进度）；
// hintUses 记录用过几次提示卡，后端据此调整提醒强度。
  assessmentContext?: { purpose?: 'PRACTICE' | 'TRANSFER'; adaptiveEnabled?: boolean; hintUses?: number } | null
// 已配好对的问答轮次，报告页的对话回放优先用它（消息流断档时仍能还原题目）。
  answerTurns?: Array<{ roundNo: number; questionMessageId: string; answerMessageId: string; question: string; answer: string; flags: readonly string[] }>
  id: string
  planId?: string | null
  taskKey?: string | null
// 追问强度（STANDARD/THREE_LAYER/PRESSURE），准备会话时透传给后端，决定每一轮挖多深。
  depth?: string
  sceneId: string
  sceneTitle: string
  status: string
  stage: string
  currentRound: number
  maxRounds: number
// channel 决定准备会话后跳哪个路由（文本训练页 / 语音 / 视频）；
// mode=DRILL 是场景卡片上的「专项练习」，直接建会话，不做录音与录像。
  channel?: 'TEXT' | 'VOICE' | 'VIDEO'
  mode?: 'STANDARD' | 'DRILL'
// 录音/录像地址，报告页的回放与按题切片都依赖它；文本场次为 null。
// durationSeconds 是整场时长，同一张报告里表达指标时间轴按它归一化。
  recordingUrl?: string | null
  durationSeconds?: number | null
  delivery?: TrainingDelivery | null
  startedAt: string
  finishedAt: string | null
  resumeFilename: string | null
  resumeOpeningDegraded: boolean
// 出题计划与覆盖进度：questionTotal/questionCovered 用于「还剩几题没问」，
// coveredQuestionIndexes 标记题库里哪些题已经考过，避免重复提问。
  questionPlan: Array<{ text: string; dimension: string | null; difficulty: string | null }>
  questionTotal: number
  questionCovered: number
  coveredQuestionIndexes?: number[]
// 开答之后就锁定岗位与题目：前端据此禁用编辑，并把 conditionsLockedReason 直接展示给用户解释原因。
  conditionsEditable?: boolean
  conditionsLockedReason?: string | null
  jdText: string | null
// 岗位描述与简历的匹配结果。degraded=true 表示这是规则估算而非模型比对，页面必须如实标注，
// requirementCount 是 JD 里识别出的要求条数，gaps 逐条给「缺什么 + 为什么 + 怎么练」。
  jobMatch?: {
    score: number
    strengths: string[]
    gaps: Array<{ requirement: string; why: string; drill: string }>
    followUps: string[]
    degraded: boolean
    requirementCount: number
  } | null
// 完整对话；报告页的对话回放、逐轮改写建议、信噪统计都从这里取。
  messages: TrainingMessage[]
}

// 四维评分，每维满分 5；key 的顺序就是报告页的展示顺序。ScoreDimension 是它的键类型，
// 后端返回维度名时一律以它为唯一真源，不要在页面里另写字符串常量。
export interface Scores {
  logic: number
  relevance: number
  correctness: number
  concision: number
}

export type ScoreDimension = keyof Scores

// 专项能力练习的单次作答记录（GET 能力练习详情时一起下发）：answer 是这次写的新回答，
// score/answerQuote/strength/gap/nextAction 是后端对这一遍的评分与改进指向，attempts 按时间倒序最有用。
export interface AbilityAttempt {
  id: string
  answer: string
  score: number
  answerQuote: string
  strength: string
  gap: string
  nextAction: string
  createdAt: string
}

// 能力专项练习场：从某份报告里挑一个维度（focus）单独练。
// 关键字段：baselineScore 是原报告该项得分（用来对比进步）、reviewTurns 是原场次的对应轮次上下文、
// reportSuggestions 是原报告的改写建议、attempts 是本题已经练过的历史。dimensionLabel 是中文维度名。
export interface AbilityPractice {
  evaluationId: string
  sessionId: string
  sceneId: string
  sceneTitle: string
  roundCount: number
  overallScore: number
  reportSummary: string
  dimension: ScoreDimension
  dimensionLabel: string
  baselineScore: number
  reportDegraded: boolean
  question: string
  originalAnswer: string
  evidenceQuote: string | null
  evidenceReason: string | null
  targetAction: string
  reviewTurns: Array<{
    roundNo: number
    question: string
    answer: string
    flags: string[]
    isFocusEvidence: boolean
  }>
  reportSuggestions: Array<{ roundNo: number; problem: string; original: string; rewrite: string }>
  attempts: AbilityAttempt[]
}

// 话术版本：content 是待改写的正文，original 是改写前的原文（用于对照），favorite 影响列表排序。
export interface ScriptVersion {
  id: string
  sceneId: string | null
  createdAt: string | null
  style: string
  original: string | null
  content: string
  highlights: string[]
  favorite: boolean
}

// 错题本条目。status/canResolve 由后端判定：已经练过并达标的条目不再允许标记解决。
export interface MistakeItem {
  sessionId: string
  sceneId: string | null
  sceneTitle: string
  dimension: string
  score: number
  roundNo: number
  question: string
  quote: string
  reason: string
  nextAction: string
  status: 'PENDING' | 'RESOLVED'
  canResolve: boolean
  generatedCount: number
  practiceSceneId: string | null
  createdAt: string
}

// 单轮改写建议（POST /training-sessions/{id}/messages/{roundNo}/rewrite）：只针对这一句，
// degraded=true 表示由规则生成而非模型生成，页面据此决定是否标注。
export interface MessageRewrite {
  roundNo: number
  original: string
  rewrite: string
  reason: string
  flags: readonly string[]
  degraded: boolean
}

// 评分报告主体。qualityStatus 是可信度状态（转写不足/规则兜底/待复核都在这上面），
// degraded=true 表示这一份是本地规则评分而非大模型语义评分，页面要提供「重新评分」入口。
export interface Evaluation {
  assessment?: import('./contracts/interviewAssessment').InterviewAssessment | null
  qualityStatus?: 'VERIFIED' | 'PENDING_RESCORE' | 'INSUFFICIENT_EVIDENCE' | 'RULE_BASED' | 'LIMITED_SAMPLE' | 'REVIEW_REQUIRED'
  answeredRounds?: number
  missingEvidenceDimensions?: Array<keyof Scores>
  eligibleForGrowth?: boolean
  revision?: number
  revisionHistory?: Array<{ revision: number; createdAt: string; overallScore: number; summary: string; evidence: ScoreEvidence[] }>
  questionTypes?: Array<{ roundNo: number; type: 'EXPERIENCE' | 'KNOWLEDGE' | 'SOLUTION' | 'MOTIVATION' }>
  id: string
  sessionId: string
  scores: Scores
  overallScore: number | null
  scoreUnavailableReason?: string | null
// 不计分的表达风险（命令式、推责、绝对化）；只做提醒，不能拿它扣分。
  riskFlags?: string[]
  summary: string
  suggestions: Array<{ roundNo: number; problem: string; original: string; rewrite: string; reference?: string }>
  styleTags: string[]
  createdAt: string
  degraded: boolean
  reference?: string | null
  upgrades?: Array<{ original: string; problem: string; improved: string; type: string }>
  stability?: { samples: number; maxSpread: number; reliable: boolean } | null
  evidence: ScoreEvidence[]
  planId: string | null
  technicalChecks?: Array<{ roundNo: number; quote: string; verdict: string; reason: string }>
// 上一次同场景的成绩快照，页面据此算「比上次高几分」；为 null 表示没有可比场次，不要拿 0 兜底。
  previousScores: Scores | null
  previousOverall: number | null
  speechStats: {
    totalChars: number
    rounds: number
    fillerTotal: number
    fillerRate: number
    avgSentenceLength: number
    avgRoundLength: number
    topFillers: Array<{ word: string; count: number }>
  } | null
}

// 扣分证据：把维度、轮次、问题/回答原文和引用的那句话绑在一起，报告页据此跳到「扣在哪一句」。
export interface ScoreEvidence {
  dimension: keyof Scores
  roundNo: number
  questionMessageId: string
  answerMessageId: string
  question: string
  answer: string
  quote: string
  reason: string
  nextAction: string
  resumeQuote: string | null
}

// 微课：progress 是 0-1 的完成比例，completed 由后端算好（前端不自己判断进度是否达标）。
export interface Course {
  id: string
  title: string
  dimension: string
  minutes: number
  description: string
  content: string
  progress: number
  completed: boolean
}

export interface AdminUserRecord {
  id: string
  email: string
  displayName: string
  role: 'STUDENT' | 'ADMIN'
  active: boolean
  bio: string | null
  createdAt: string
}

// 题库单题（管理端与场景出题计划共用）：rubric 是该题的打分细则，来自 contracts/interviewAssessment。
export interface QuestionItem {
  text: string
  dimension: string | null
  difficulty: string | null
  rubric?: import('./contracts/interviewAssessment').QuestionRubric | null
}

export interface AdminSceneRecord extends Omit<Scene, 'favorite'> {
  active: boolean
  coreIdea?: string
  questionBank: QuestionItem[]
  sessionCount?: number
  coveredSessionCount?: number
}

export interface AdminCourseRecord extends Course { active: boolean }

export interface AdminLearnerRow {
  userId: string
  name: string
  email: string
  active: boolean
  sessions: number
  finished: number
  averageScore: number | null
  lastTrainedAt: string | null
}

export interface AdminSessionRecord {
  id: string
  userId: string
  sceneTitle: string
  userName: string
  email: string
  status: string
  rounds: number
  startedAt: string
  overallScore: number | null
}

// 计划任务的跳转类型：前端据此决定点任务后进课程、训练、话术改写还是报告页。
export type PlanTaskAction = 'COURSE' | 'TRAINING' | 'REWRITE' | 'RETEST' | 'SCENE' | 'REVIEW' | 'VIDEO' | 'VOICE' | 'REPORT'

// 计划任务的个性化微课：steps 是分步讲解，exercise 是练手题；aiGenerated=false 表示是兜底模板，
// 页面需要如实标注「通用讲解」而不是模型生成。
export interface PersonalizedLesson {
  title: string
  intro: string
  steps: ReadonlyArray<{ title: string; explanation: string; example: string }>
  exercise: string
  aiGenerated: boolean
}

export interface LessonResponse {
  lesson: PersonalizedLesson
  source: { title: string; description: string; content: string }
}

export interface LessonVideoChapter {
  title: string
  start: number
  duration: number
}

/** 微课视频生成进度（GET/POST /training-plans/{id}/lesson/video[/state]） */
export interface LessonVideoState {
  jobId?: string | null
  status: 'PENDING' | 'RUNNING' | 'DONE' | 'FAILED'
  progress: number
  stage?: string | null
  url?: string | null
  chapters?: ReadonlyArray<LessonVideoChapter>
  error?: string | null
}

// 计划里的一个任务。key 是任务在计划内的标识，配合 planId 构成完成/回写的接口路径；
// completedSteps 与 learningProgress 是断点续学的依据，practice* 与 rewrite* 分别是练习和改写的判定结果。
export interface TrainingPlanTask {
  key: string
  day: number
  task: string
  actionType: PlanTaskAction
  dimension?: string | null
  completed: boolean
  completedAt: string | null
  evidence: string | null
  courseId: string | null
  sceneId: string | null
  sourceSessionId: string | null
  lesson: PersonalizedLesson | null
  completedSteps: readonly number[]
  learningProgress: number
  practiceAnswer: string | null
  practiceFeedback: string | null
  practicePassed: boolean
  practiceDegraded: boolean
  channel?: string
  depth?: string
  learned?: boolean
  rewriteFeedback: string | null
  rewritePassed: boolean
  rewriteDegraded: boolean
}

// 复测对比：同一 focus 维度下「训练前」与「复测后」的四维差值，status 决定页面用哪种语气给结论。
export interface ScoreComparison {
  baselineSessionId: string
  retestSessionId: string
  sceneId: string
  baselineScores: Scores
  retestScores: Scores
  scoreDeltas: Record<keyof Scores, number>
  baselineOverall: number
  retestOverall: number
  overallDelta: number
  focusDelta: number
  status: 'IMPROVED' | 'NEEDS_PRACTICE' | 'PROVISIONAL'
  recommendation: string
}

// 训练计划。前端只把 status=ACTIVE 的计划当作「当前计划」展示；tasks 是整份快照，
// 所有写接口都返回完整的计划，前端整份替换而不自行推算 progress。
export interface TrainingPlan {
  transfer?: import('./contracts/interviewAssessment').TransferOverview | null
  sequence: number
  id: string
  title: string
  focusDimension: string
  status: 'ACTIVE' | 'COMPLETED' | 'SUPERSEDED' | 'ARCHIVED'
  progress: number
  tasks: readonly TrainingPlanTask[]
  comparison: ScoreComparison | null
  createdAt: string
}

