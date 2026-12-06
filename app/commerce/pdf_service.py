from __future__ import annotations

from io import BytesIO
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.commerce.models import Invoice, Order


def _money(value: object) -> str:
    return f"INR {int(value or 0) / 100:,.2f}"


def _esc(value: object) -> str:
    """Escape user-supplied text so ReportLab paragraph markup cannot be injected."""
    return xml_escape(str(value or ""))


def render_invoice_pdf(order: Order, invoice: Invoice) -> bytes:
    output = BytesIO()
    doc = SimpleDocTemplate(
        output, pagesize=A4, rightMargin=14 * mm, leftMargin=14 * mm, topMargin=12 * mm, bottomMargin=12 * mm
    )
    styles = getSampleStyleSheet()
    seller, buyer, totals = invoice.seller_snapshot, invoice.customer_snapshot, invoice.totals_snapshot
    title = "TAX INVOICE" if invoice.document_type == "tax_invoice" else "ORDER SUMMARY"
    story = [Paragraph(f"<b>{title}</b> &nbsp; {_esc(invoice.document_number)}", styles["Title"]), Spacer(1, 4 * mm)]
    story.append(
        Table(
            [
                [
                    Paragraph(
                        f"<b>{_esc(seller.get('legal_business_name') or seller.get('brand_name'))}</b><br/>{_esc(seller.get('business_address'))}<br/>GSTIN: {_esc(seller.get('gstin') or 'Not configured')}<br/>State code: {_esc(seller.get('supplier_state_code') or '-')}",
                        styles["BodyText"],
                    ),
                    Paragraph(
                        f"<b>Invoice date:</b> {invoice.issued_at:%d %b %Y}<br/><b>Order:</b> {_esc(order.order_number)}<br/><b>Place of supply:</b> {_esc(buyer.get('state'))} ({_esc(buyer.get('state_code') or '-')})<br/><b>Reverse charge:</b> {'Yes' if seller.get('reverse_charge_applicable') else 'No'}",
                        styles["BodyText"],
                    ),
                ]
            ],
            colWidths=[105 * mm, 70 * mm],
            style=TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
                    ("PADDING", (0, 0), (-1, -1), 6),
                ]
            ),
        )
    )
    story += [
        Spacer(1, 4 * mm),
        Paragraph(
            f"<b>Bill to / Ship to</b><br/>{_esc(buyer.get('name'))}<br/>{_esc(buyer.get('address'))}<br/>{_esc(buyer.get('city'))}, {_esc(buyer.get('district'))}, {_esc(buyer.get('state'))} - {_esc(buyer.get('pincode'))}<br/>{_esc(buyer.get('phone'))}<br/>GSTIN: {_esc(buyer.get('gstin') or 'Unregistered')}",
            styles["BodyText"],
        ),
        Spacer(1, 4 * mm),
    ]
    data = [["Item / HSN", "Qty", "Taxable", "GST", "CGST", "SGST", "IGST", "Total"]]
    for line in totals.get("lines", []):
        variant_label = str(line.get("variant") or "").strip()
        description = f"{_esc(line['description'])}"
        if variant_label:
            description += f" ({_esc(variant_label)})"
        data.append(
            [
                f"{description}\nHSN {_esc(line['hsn_code'] or '-')}",
                f"{line['quantity']} {line['unit']}",
                _money(line["taxable_minor"]),
                f"{line['tax_rate_basis_points'] / 100:g}%",
                _money(line["cgst_minor"]),
                _money(line["sgst_minor"]),
                _money(line["igst_minor"]),
                _money(line["gross_minor"]),
            ]
        )
    table = Table(
        data, repeatRows=1, colWidths=[45 * mm, 14 * mm, 25 * mm, 15 * mm, 23 * mm, 23 * mm, 23 * mm, 25 * mm]
    )
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#184f3a")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("PADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story += [table, Spacer(1, 4 * mm)]
    summary = [
        ["Taxable value", _money(totals.get("taxable_minor"))],
        ["CGST", _money(totals.get("cgst_minor"))],
        ["SGST", _money(totals.get("sgst_minor"))],
        ["IGST", _money(totals.get("igst_minor"))],
        ["Shipping", _money(totals.get("shipping_minor"))],
        ["Invoice total", _money(totals.get("total_minor"))],
    ]
    story.append(
        Table(
            summary,
            colWidths=[40 * mm, 35 * mm],
            hAlign="RIGHT",
            style=TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                    ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                    ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                    ("PADDING", (0, 0), (-1, -1), 4),
                ]
            ),
        )
    )
    story += [
        Spacer(1, 5 * mm),
        Paragraph(
            f"<b>Terms:</b> {_esc(seller.get('invoice_terms') or '-')}<br/><br/><b>For {_esc(seller.get('legal_business_name') or seller.get('brand_name'))}</b><br/><br/>{_esc(seller.get('authorized_signatory') or 'Authorised Signatory')}",
            styles["BodyText"],
        ),
    ]
    if invoice.document_type != "tax_invoice":
        story.insert(
            1,
            Paragraph(
                "Not a statutory tax invoice; GST configuration is incomplete or unverified.",
                styles["BodyText"],
            ),
        )
    doc.build(story)
    return output.getvalue()
