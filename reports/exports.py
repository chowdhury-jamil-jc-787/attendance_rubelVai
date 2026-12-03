from datetime import datetime, date
from decimal import Decimal
from io import BytesIO
from html import escape
from django.conf import settings
from django.http import HttpResponse
from django.core.exceptions import ValidationError
from django.utils import timezone
from .services import display


def excel(company,title,note,headers,rows,filters):
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter
    wb=Workbook(); ws=wb.active; ws.title='Report'
    size=len(headers)
    for row, text in enumerate((company.name, title, note, filters),1):
        ws.merge_cells(start_row=row,start_column=1,end_row=row,end_column=size)
        c=ws.cell(row,1,text); c.data_type='s'; c.font=Font(bold=row<=2,size=15 if row==1 else 11,color='FFFFFF' if row<=2 else '475569'); c.alignment=Alignment(horizontal='center',vertical='center',wrap_text=True)
        if row<=2: c.fill=PatternFill('solid',fgColor='1E3A8A')
        ws.row_dimensions[row].height=40 if row in (3,4) else 25
    ws.append(headers)
    side=Side(style='thin',color='CBD5E1'); border=Border(left=side,right=side,top=side,bottom=side)
    for c in ws[5]:
        c.font=Font(bold=True,color='FFFFFF'); c.fill=PatternFill('solid',fgColor='2563EB'); c.alignment=Alignment(horizontal='center',vertical='center',wrap_text=True); c.border=border
    for values in rows:
        ws.append([display(x) if isinstance(x,datetime) else x for x in values])
        for c,value in zip(ws[ws.max_row],values):
            # Prevent formula injection; text originating in the ERP is literal.
            if isinstance(c.value,str): c.data_type='s'
            if isinstance(value,Decimal): c.number_format='#,##0.00####;[Red](#,##0.00####)'
            elif isinstance(value,date) and not isinstance(value,datetime): c.number_format='yyyy-mm-dd'
            c.alignment=Alignment(horizontal='center',vertical='center',wrap_text=True); c.border=border
            if ws.max_row%2==0: c.fill=PatternFill('solid',fgColor='F1F5F9')
    for i,head in enumerate(headers,1):
        longest=max([len(head)]+[len(display(r[i-1])) for r in rows[:300]])
        ws.column_dimensions[get_column_letter(i)].width=min(42,max(14,longest+3))
    ws.freeze_panes='A6'; ws.auto_filter.ref=f'A5:{get_column_letter(size)}{max(5,ws.max_row)}'; ws.sheet_view.showGridLines=False
    ws.print_title_rows='1:5'; ws.sheet_properties.pageSetUpPr.fitToPage=True; ws.page_setup.orientation='landscape'; ws.page_setup.fitToWidth=1; ws.page_setup.fitToHeight=0
    out=BytesIO(); wb.save(out)
    return out.getvalue()


def pdf(company,title,note,headers,rows,filters):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4,A3,landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, LongTable, TableStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if len(rows)>2500: raise ValidationError('PDF export is limited to 2,500 rows. Use Excel or narrow the filters.')
    font='Helvetica'; font_path=getattr(settings,'REPORTS_PDF_FONT',None)
    if font_path:
        pdfmetrics.registerFont(TTFont('ERPReportsFont',font_path)); font='ERPReportsFont'
    else:
        texts=[company.name,title,note,filters,*headers]+[display(v) for row in rows for v in row]
        if any(any(ord(ch)>255 and ch not in '—–’“”' for ch in str(text)) for text in texts):
            raise ValidationError('This report contains non-Latin text. Configure REPORTS_PDF_FONT or use Excel / browser print to preserve the text.')
    out=BytesIO(); pagesize=landscape(A3 if len(headers)>9 else A4)
    doc=SimpleDocTemplate(out,pagesize=pagesize,rightMargin=26,leftMargin=26,topMargin=32,bottomMargin=32,title=title,author=company.name)
    normal=ParagraphStyle('normal',fontName=font,fontSize=8,leading=10,alignment=1,textColor=colors.HexColor('#172033'),wordWrap='CJK')
    head=ParagraphStyle('head',parent=normal,textColor=colors.white,fontSize=8)
    heading=ParagraphStyle('heading',parent=normal,fontSize=17,leading=20,textColor=colors.HexColor('#1e3a8a'))
    def p(value,style=normal): return Paragraph(escape(display(value)).replace('\n','<br/>'),style)
    content=[p(company.name,heading),Spacer(1,5),p(title,heading),Spacer(1,6),p(note),p(filters),Spacer(1,12)]
    data=[[p(h,head) for h in headers]]+[[p(v) for v in row] for row in rows]
    if not rows: data.append([p('No matching records')]+[p('')]*(len(headers)-1))
    weights=[max(9,min(24,max([len(h)]+[len(display(r[i])) for r in rows[:100]]))) for i,h in enumerate(headers)]
    available=pagesize[0]-52; widths=[available*w/sum(weights) for w in weights]
    table=LongTable(data,colWidths=widths,repeatRows=1,splitByRow=1)
    table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#1e3a8a')),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#f1f5f9')]),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#cbd5e1')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('ALIGN',(0,0),(-1,-1),'CENTER'),('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]))
    content.append(table)
    def footer(canvas,doc):
        canvas.setFont(font,8); canvas.setFillColor(colors.HexColor('#64748b')); canvas.drawString(26,16,'ERP Reports | '+timezone.localtime().strftime('%Y-%m-%d %H:%M')); canvas.drawRightString(pagesize[0]-26,16,f'Page {doc.page}')
    doc.build(content,onFirstPage=footer,onLaterPages=footer)
    return out.getvalue()
