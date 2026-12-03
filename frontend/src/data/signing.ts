/** 审签委派接口的请求与回执类型。 */

export type Delegation = {
  id: number
  项目: number
  项目名称: string
  负责人: string
  代理人: string
  起始日期: string
  结束日期: string
  状态: string
  方案ids: number[]
  方案编号: string
  方案版本: string
  收回生效时点?: string | null
}

export type WorkItem = {
  id: number
  项目: number
  项目名称: string
  方案id: number
  方案编号: string
  方案版本: string
  代理人: string
  渠道: string
  受理时点: string
  受理凭证: string
  委派id: number
  授权起始: string
  授权结束: string
  授权期限: string
  状态: string
  委派现状?: string
}

export type Decision = {
  决定id: number
  请求编号: string
  项目: number
  方案id: number
  方案编号: string
  签署者: string
  渠道: string
  受理时点: string
  委派id: number
  授权期限: string
  结果: string
  启用结果: string
  依据说明: string
  重放?: boolean
  说明?: string
}

export type SigningResponse<T> = {
  ok: boolean
  message: string
  code?: string | null
} & T

export type Enablement = {
  项目: number
  项目名称: string
  本次启用结果: {
    方案id: number
    方案编号: string
    方案版本: string
    启用结果: string
    本次决定id: number
    签署者: string
    受理时点: string
    渠道: string
    授权期限: string
    生效时点: string
  }[]
  历史授权: {
    决定id: number
    委派id: number
    签署者: string
    受理时点: string
    授权期限: string
    结果: string
  }[]
}
