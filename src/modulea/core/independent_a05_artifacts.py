"""独立 A05 结果工作簿及两套可打印的 GO/KEGG 向量图。"""
from math import log10
import textwrap

from contracts import require

GROUPS = {
    'BP': ('GO 生物过程（BP）', 'GO Biological Process (BP)'),
    'CC': ('GO 细胞组分（CC）', 'GO Cellular Component (CC)'),
    'MF': ('GO 分子功能（MF）', 'GO Molecular Function (MF)'),
    'KEGG': ('KEGG 通路', 'KEGG Pathways'),
}


def write_report(path, result, reports, input_audit, significant_kegg):
    """生成可筛选工作簿，汇报用表与完整显著性核对表单独列出。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    workbook.remove(workbook.active)

    # 字符串按文本写入，保留上传原文，不将用户内容变成表格公式。
    def add_sheet(name, headings, data, widths):
        sheet = workbook.create_sheet(name)
        for number, values in enumerate((headings, *data), 1):
            for column, value in enumerate(values, 1):
                cell = sheet.cell(number, column, value)
                if isinstance(value, str):
                    cell.data_type = 's'
                if number == 1:
                    cell.fill = PatternFill('solid', fgColor='0F5E6E')
                    cell.font = Font(color='FFFFFF', bold=True)
                elif headings[column - 1] in ('原始 P 值', 'BH 校正 P 值', 'q 值') and isinstance(value, (int, float)):
                    cell.number_format = '0.000E+00'
            sheet.row_dimensions[number].height = 18
        if name == '概况':
            for row in sheet.iter_rows(min_row=2):
                for cell in row:
                    cell.alignment = Alignment(vertical='center', wrap_text=True)
        for column, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(column)].width = width
        sheet.freeze_panes = 'A2'
        sheet.auto_filter.ref = sheet.dimensions
        return sheet

    kegg = result['kegg']
    provided = result['input']
    metrics = [
        ('输入', provided.get('filename', '粘贴的基因列表')),
        ('工作表', provided.get('sheet', '')),
        ('输入条目', provided['input_count']), ('映射至 Entrez 的不同基因', provided['mapped_count']),
        ('重复项', provided['duplicate_count']), ('未纳入身份项', provided['issue_count']),
        ('统计', '传统人类 GO/KEGG 过度代表分析。按 BP、CC、MF、KEGG 分别计算背景并独立进行 BH 校正。'),
        ('检验范围', '每条实际背景基因数为 10–500 且当前组有效输入有命中。主要显著条件为 BH 校正 P < 0.05。'),
        ('KEGG 原显著', kegg['original']), ('KEGG 报告保留', kegg['retained']),
        ('KEGG Human Diseases 排除', kegg['excluded']), ('KEGG 分类待核', kegg['unresolved']),
        ('KEGG 分类来源', kegg['source_url']), ('KEGG 分类快照日期', kegg['snapshot_date']),
        ('报告排序', '按原 BH 校正 P 值、条目编号升序。图示 GO 各前 10，KEGG 前 20。'),
        ('完整统计', '另附 JSON，含所有原始检验、显著、未检验、各组背景、有效输入以及原 BH 校正结果。'),
        ('图示待核译', '、'.join(result['pending_translations']) or '0'),
        ('说明', '统计富集描述基因集合的过度代表。')
    ]
    for group in result['groups']:
        metrics.append((group['group'], f"背景 {group['background_count']} / 有效输入 {group['effective_count']} / "
                       f"检验 {group['tested_count']} / 原显著 {group['significant_count']}"))
    overview = add_sheet('概况', ('项目', '值'), metrics, (30, 104))
    for index in (8, 9, 16, 17, 18, 19):
        overview.row_dimensions[index].height = 32
    for group, rows in reports.items():
        headings = ('报告序位', '原显著序位', '编号', '中文名', '原英文名', '译名来源', '命中数', 'GeneRatio',
                    'BgRatio', '原始 P 值', 'BH 校正 P 值', 'q 值', '命中基因符号', '命中 Entrez')
        records = [(row['rank'], row['original_rank'], row['ID'], row['description_zh'] or row['english'],
                    row['english'], row['translation_source'], row['Count'], row['GeneRatio'], row['BgRatio'],
                    row['pvalue'], row['p.adjust'], row['qvalue'], row['gene_symbols'], row['geneID'])
                   for row in rows]
        widths = [12, 14, 16, 35, 60, 45, 11, 14, 14, 18, 18, 18, 45, 45]
        if group == 'KEGG':
            headings += ('官方分类', '官方条目')
            records = [(*record, ' / '.join(dict.fromkeys(item['category'] for item in row['classification']['classes'])),
                        row['classification']['source']) for record, row in zip(records, rows)]
            widths += [31, 44]
        add_sheet('KEGG 报告' if group == 'KEGG' else f'GO {group}', headings, records, widths)
    decisions = {'retain': '报告保留', 'exclude': '报告排除', 'unclassified': '分类待核（暂不展示）'}
    records = []
    for rank, row in enumerate(significant_kegg, 1):
        classification = row['classification']
        categories = sorted({item['category'] for item in classification.get('classes', [])})
        records.append((rank, row['ID'], row['english'], row['description_zh'] or row['english'],
                        row['pvalue'], row['p.adjust'], ' / '.join(categories) or '未找到分类',
                        decisions[classification['decision']], classification['reason'], classification['source']))
    add_sheet('KEGG 显著性全表', ('原显著序位', '编号', '原英文名', '中文名', '原始 P 值', 'BH 校正 P 值',
                              '官方分类', '报告范围', '判定原因', '分类来源'),
              records, (14, 16, 60, 35, 18, 18, 40, 24, 44, 52))
    labels = {'matched': '已纳入', 'duplicate': '重复', 'unmapped': '未映射',
              'ambiguous_or_conflicting': '身份歧义或冲突', 'missing_entrez': '缺少 Entrez'}
    add_sheet('输入核对', ('原行', '输入', 'HGNC 核对列', '核对结果', 'HGNC 编号', '基因符号', 'Entrez',
                           '候选身份', '说明'),
              [(row['line'], row['input'], row['companion'], labels[row['status']], row.get('target_id', ''),
                row.get('symbol', ''), row.get('entrez_id', ''), row.get('candidates', ''), row.get('reason', ''))
               for row in input_audit], (12, 22, 20, 22, 18, 18, 16, 27, 42))
    workbook.save(path)


def find_chinese_font(settings):
    """读取已配置或当前系统实际可用的中文字体。"""
    from matplotlib.font_manager import FontProperties, fontManager

    if settings.font_regular:
        require(settings.font_regular.is_file(), '配置的 PDF 中文字体文件不存在')
        return FontProperties(fname=settings.font_regular)
    preferred = ('Microsoft YaHei', 'PingFang SC', 'Noto Sans CJK SC', 'Source Han Sans SC', 'SimHei')
    fonts = {face.name.casefold(): face.fname for face in fontManager.ttflist}
    path = next((fonts[name.casefold()] for name in preferred if name.casefold() in fonts), None)
    require(path, '未找到支持中文的 PDF 字体，请在工作台配置 font_regular')
    return FontProperties(fname=path)


def draw_chart(plt, group, rows, summary, result, mode, chinese, font):
    """用同一批已选条目绘制本语言的柱状图或气泡图。"""
    from matplotlib import cm, colors, ticker

    def row_label(row):
        if chinese and not row['description_zh']:
            return '\n'.join(textwrap.wrap(row['english'], width=46))
        label = row['description_zh'] if chinese else row['english']
        return '\n'.join(textwrap.wrap(label, width=25 if chinese else 48))

    labels = [row_label(row) for row in rows]
    heights = max((label.count('\n') + 1 for label in labels), default=1)
    height = max(4.5, 2.65 + max(.42, heights * .18) * len(rows))
    figure, axis = plt.subplots(figsize=(10.7, height))
    figure.subplots_adjust(left=.42, right=.85, top=1 - 1.43 / height, bottom=.84 / height)
    ink = '#213947'
    family = GROUPS[group][0 if chinese else 1]
    kind = ('气泡图' if mode == 'bubble' else '柱状图') if chinese else ('Bubble plot' if mode == 'bubble' else 'Bar chart')
    title = f'{family} · {kind}'
    active = summary['effective_count']
    total = summary['significant_count']
    if chinese:
        subtitle = f'有效输入 {active:,} 个基因 · 原显著 {total:,} 条 · 图示 {len(rows)} 条 · BH 校正 P < 0.05'
    else:
        subtitle = f'{active:,} effective genes · {total:,} significant terms · {len(rows)} shown · BH-adjusted P < 0.05'
    figure.text(.065, 1 - .44 / height, title, fontsize=17, fontproperties=font, color=ink, va='center')
    figure.text(.065, 1 - .81 / height, subtitle, fontsize=10, fontproperties=font, color=ink, va='center')
    if group == 'KEGG':
        excluded = result['kegg']['excluded']
        unresolved = result['kegg']['unresolved']
        scope = (f'报告排除 {excluded} 条人类疾病分类，{unresolved} 条分类待核。' if chinese
                 else f'Report scope excludes {excluded} Human Diseases terms and {unresolved} unclassified terms.')
        figure.text(.065, 1 - 1.1 / height, scope, fontsize=9, fontproperties=font, color='#465B65', va='center')
    if not rows:
        if total:
            blank = '在本次报告范围内无条目' if chinese else 'No significant terms in this report scope'
        else:
            blank = '本组无显著富集条目' if chinese else 'No significant enrichment in this group'
        axis.text(.5, .56, blank, ha='center', va='center', transform=axis.transAxes, fontproperties=font)
        axis.set_axis_off()
        return figure

    logs = [-log10(max(row['p.adjust'], 1e-300)) for row in rows]
    lo, hi = min(logs), max(logs)
    norm = colors.Normalize(lo, hi) if lo < hi else colors.Normalize(lo - .5, hi + .5)
    palette = colors.LinearSegmentedColormap.from_list('a05', ('#397FB0', '#C64048'))
    counts = [row['Count'] for row in rows]
    positions = list(range(len(rows)))
    bubble = mode == 'bubble'
    values = [number / active for number in counts] if bubble else counts
    axis.set_axisbelow(True)
    axis.grid(axis='x', color='#E4EBEE', linewidth=.8)
    axis.set_yticks(positions, labels=labels, fontsize=9, fontproperties=font)
    if bubble:
        axis.scatter(values, positions, s=[188 * n / max(counts) for n in counts],
                     c=logs, norm=norm, cmap=palette, edgecolors='white', linewidth=.5, zorder=3)
        xlabel = '基因比例（命中数／本组有效输入数）' if chinese else 'Gene ratio (hits / effective genes in this group)'
        axis.xaxis.set_major_formatter(ticker.PercentFormatter(1, decimals=1))
    else:
        axis.barh(positions, values, height=.6, color=palette(norm(logs)), edgecolor='none')
        xlabel = '命中基因数' if chinese else 'Hit gene count'
        axis.xaxis.set_major_locator(ticker.MaxNLocator(integer=True, nbins=6))
    axis.set_xlabel(xlabel, fontproperties=font, fontsize=10)
    axis.set_xlim(0, max(values) * 1.24)
    axis.set_ylim(len(rows) - .44, -.56)
    axis.tick_params(axis='both', labelcolor=ink, length=0)
    for spine in ('top', 'right', 'left'):
        axis.spines[spine].set_visible(False)
    axis.spines['bottom'].set_color('#B8C8CF')
    for value, y, count in zip(values, positions, counts):
        axis.annotate(str(count), (value, y), xytext=(10 if bubble else 6, 0),
                      textcoords='offset points', va='center', fontsize=8.6, color=ink)
    color_axis = figure.add_axes([.888, .85 / height, .013, (height - 2.28) / height])
    bar = figure.colorbar(cm.ScalarMappable(norm=norm, cmap=palette), cax=color_axis)
    bar.solids.set_rasterized(False)
    color_label = '-log10(BH 校正 P)' if chinese else '-log10(BH-adjusted P)'
    bar.set_label(color_label, fontproperties=font, fontsize=9)
    bar.outline.set_visible(False)
    foot = ('气泡面积表示命中基因数。' if bubble else '柱长表示命中基因数。') if chinese else (
        'Bubble area represents hit gene count.' if bubble else 'Bar length represents hit gene count.')
    figure.text(.065, .27 / height, foot, fontproperties=font, fontsize=9, color='#465B65')
    return figure


def write_pdfs(folder, settings, files, result, selected, *, only_chinese=False):
    """保存两份各八页 PDF，使用同一报告范围和数值。"""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.font_manager import FontProperties

    chinese_font = find_chinese_font(settings)
    summaries = {row['group']: row for row in result['groups']}
    with matplotlib.rc_context({'pdf.fonttype': 42, 'axes.unicode_minus': False, 'text.parse_math': False}):
        for key, chinese, font in (('pdf_zh', True, chinese_font), ('pdf_en', False, FontProperties(family='DejaVu Sans'))):
            if only_chinese and not chinese:
                continue
            title = 'GO 与 KEGG 传统富集' if chinese else 'Traditional GO and KEGG enrichment'
            with PdfPages(folder / files[key][0], metadata={'Title': title}) as document:
                for group in GROUPS:
                    for mode in ('bar', 'bubble'):
                        figure = draw_chart(plt, group, selected[group], summaries[group], result, mode, chinese, font)
                        try:
                            document.savefig(figure)
                        finally:
                            plt.close(figure)
                require(document.get_pagecount() == 8, '富集 PDF 页数校验失败')
