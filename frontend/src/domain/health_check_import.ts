/** 院外体检报告收件的纯前端数据层：类型、示例数据和导入模板。 */

export type ImportedItem = {
  项目: string
  结果: string
  单位?: string
  参考范围?: string
  结果版本?: number | null
  有效?: boolean
  待复核?: boolean
  说明?: string
}

export type ImportReceipt = {
  id: number
  回执编号: string
  批次ID: number
  批次编号: string
  序号: number
  文件名: string
  文件指纹: string
  报告类型: string
  收件状态: string
  确认状态: string
  回写状态: string
  导入人: string
  导入时间: string
  报告日期?: string
  体检机构?: string
  老人姓名?: string
  预约ID?: number | null
  预约编号?: string
  健康档案ID?: number | null
  档案编号?: string
  关联老人ID?: number | null
  项目列表: ImportedItem[]
  问题: string[]
  更正目标回执?: string
  重复于回执?: string
  补件于回执?: string
  回写结果?: Record<string, unknown> | null
  status: string
  pending: boolean
  abnormal: boolean
}

export type PendingReview = {
  id: string
  回执ID: number
  回执编号: string
  批次编号?: string
  文件名?: string
  预约ID?: number | null
  预约编号?: string
  档案编号?: string
  项目: string
  结果?: string
  原因: string
  类型: string
  状态: string
}

export type ImportBatch = {
  id: number
  批次编号: string
  来源: string
  导入人: string
  文件数: number
  收件数: number
  待复核数: number
  已拒绝数: number
  重复投递数: number
  创建时间: string
  status: string
  pending: boolean
  abnormal: boolean
}

export type ImportResult = {
  ok: boolean
  message: string
  batch?: ImportBatch
  batch_id?: number
  批次编号?: string
  receipts: ImportReceipt[]
  回执: ImportReceipt[]
  accepted: number
  pending_review: number
  rejected: number
  duplicates: number
}

/** 收件工作台默认带出的院外报告：同一轮里既有考核项目，也有机构更正。 */
export const SAMPLE_REPORTS = [
  {
    文件名: '刘建国-院外体检报告.pdf',
    报告类型: '体检报告',
    预约编号: 'APPT-2025-0007',
    档案编号: 'HEAL-0003',
    老人姓名: '刘建国',
    体检机构: '市第一人民医院',
    报告日期: '2025-11-20',
    项目列表: [
      { 项目: '空腹血糖', 结果: '7.2', 单位: 'mmol/L', 参考范围: '3.9-6.1' },
      { 项目: '收缩压', 结果: '160', 单位: 'mmHg', 参考范围: '90-140' },
    ],
  },
  {
    文件名: '刘建国-考核项目结果.pdf',
    报告类型: '考核项目结果',
    预约编号: 'APPT-2025-0007',
    档案编号: 'HEAL-0003',
    老人姓名: '刘建国',
    体检机构: '市第一人民医院',
    报告日期: '2025-11-20',
    项目列表: [{ 项目: '认知评估 MMSE', 结果: '24', 单位: '分', 参考范围: '≥27' }],
  },
  {
    文件名: '刘建国-机构更正报告.pdf',
    报告类型: '机构更正报告',
    预约编号: 'APPT-2025-0007',
    档案编号: 'HEAL-0003',
    老人姓名: '刘建国',
    体检机构: '市第一人民医院',
    报告日期: '2025-11-21',
    更正回执: '刘建国-院外体检报告.pdf',
    项目列表: [{ 项目: '空腹血糖', 结果: '6.4', 单位: 'mmol/L', 参考范围: '3.9-6.1' }],
  },
  {
    文件名: '张德明-院外体检报告.pdf',
    报告类型: '体检报告',
    档案编号: 'HEAL-0011',
    老人姓名: '张德明',
    体检机构: '市第一人民医院',
    报告日期: '2025-11-21',
    项目列表: [{ 项目: '尿酸', 结果: '430', 单位: 'μmol/L', 参考范围: '208-428' }],
  },
]

/** 同名但缺少档案编号/预约身份的报告，默认放进待复核示例。 */
export const AMBIGUOUS_REPORT = {
  文件名: '张德明-院外报告（未带档案编号）.pdf',
  报告类型: '体检报告',
  老人姓名: '张德明',
  体检机构: '市第一人民医院',
  项目列表: [{ 项目: '尿酸', 结果: '452', 单位: 'μmol/L' }],
}

export const REPORT_TYPES = ['体检报告', '考核项目结果', '机构更正报告']

export function samplePayload(files: unknown[] = SAMPLE_REPORTS) {
  return { 导入人: '健康管理师-王', 来源: '院外报告', files }
}
