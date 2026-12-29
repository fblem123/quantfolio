import {
  PieChartOutlined,
  MessageOutlined,
  SwapOutlined,
  CompassOutlined,
  StarOutlined,
  RobotOutlined,
  BookOutlined,
} from '@ant-design/icons'
import { lazy } from 'react'

const Portfolio = lazy(() => import('../pages/Portfolio'))
const Transactions = lazy(() => import('../pages/Transactions'))
const Strategy = lazy(() => import('../pages/Strategy'))
const Watchlist = lazy(() => import('../pages/Watchlist'))
const PortfolioAssistant = lazy(() => import('../pages/PortfolioAssistant'))
const AutomationCenter = lazy(() => import('../pages/AutomationCenter'))
const KnowledgeBase = lazy(() => import('../pages/KnowledgeBase'))

export const NAV_ITEMS = [
  {
    path: '/portfolio',
    Component: Portfolio,
    icon: <PieChartOutlined />,
    label: '持仓总览',
    subtitle: '实时净值估算、仓位结构与收益归因',
  },
  {
    path: '/watchlist',
    Component: Watchlist,
    icon: <StarOutlined />,
    label: '自选观察',
    subtitle: '核心标的跟踪、K线量价与净值诊断',
  },
  {
    path: '/strategy',
    Component: Strategy,
    icon: <CompassOutlined />,
    label: '量化选股',
    subtitle: '多因子条件筛选与每日综合评分优选',
  },
  {
    path: '/transactions',
    Component: Transactions,
    icon: <SwapOutlined />,
    label: '交易流水',
    subtitle: '买卖分红台账与持仓成本联动同步',
  },
  {
    path: '/knowledge',
    Component: KnowledgeBase,
    icon: <BookOutlined />,
    label: '投研知识库',
    subtitle: 'PDF/Word/笔记入库、混合语义检索与持仓联动 RAG 问答',
  },
  {
    path: '/portfolio-assistant',
    Component: PortfolioAssistant,
    icon: <MessageOutlined />,
    label: 'AI小助手',
    subtitle: '用自然语言查询仓位占比、行业分布和行情缺失情况',
  },
  {
    path: '/automation',
    Component: AutomationCenter,
    icon: <RobotOutlined />,
    label: '自动化中心',
    subtitle: '每日巡检体检、指令/截图同步持仓与半自动迭代清单',
  },
]
