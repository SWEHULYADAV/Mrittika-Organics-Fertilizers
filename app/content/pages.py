from dataclasses import dataclass


@dataclass(frozen=True)
class StaticPage:
    title: str
    eyebrow: str
    summary: str
    sections: tuple[tuple[str, str], ...]
    review_notice: str | None = None


PAGES: dict[str, StaticPage] = {
    "about": StaticPage(
        title="Our work starts with the soil",
        eyebrow="KARNATAKA · FARM AND HOME GARDEN",
        summary="The business is being built around clear product information, dependable local support and batch-level quality reports.",
        sections=(
            (
                "What we want to make easier",
                "Farmers and home gardeners should be able to understand the pack, intended use, storage and available batch report before ordering.",
            ),
            (
                "Local support matters",
                "When product selection or dosage is unclear, customers can call, use WhatsApp or request a callback instead of guessing.",
            ),
            (
                "Growing carefully",
                "Delivery areas, products and dealer supply will expand only when stock, transport and support are ready.",
            ),
        ),
    ),
    "quality-lab": StaticPage(
        title="Check what is inside every published batch",
        eyebrow="QUALITY LABORATORY",
        summary="We do not make empty claims. You can check the published lab report of an available batch yourself using its batch number.",
        sections=(
            (
                "Find the report by batch number",
                "Use the Verify Batch page with the batch number or a QR link to see the product, test date, results and the report PDF.",
            ),
            (
                "Only approved reports become public",
                "Working notes and incomplete reports never appear on customer pages. Only the reports published by the business laboratory team are shown publicly.",
            ),
            (
                "Read the report in its correct context",
                "A lab result applies to that sample and batch only. An accreditation or legal-compliance claim is shown only when the business uploads valid evidence.",
            ),
        ),
        review_notice="Business laboratory team must replace demonstration text with its actual methods, scope, team, credentials and approved reports.",
    ),
    "faq": StaticPage(
        title="Common questions",
        eyebrow="DIRECT ANSWERS",
        summary="Common questions about ordering, dealer prices, product use and batch reports.",
        sections=(
            ("Can I order without an account?", "Yes. Retail customers can use guest checkout to place an order."),
            (
                "How do dealer rates work?",
                "Submit your business details. After approval, eligible pack special rates will appear through the wholesale login.",
            ),
            (
                "Where can I find the dosage?",
                "Approved usage details appear on the published product page. If the detail is not available, ask the team on WhatsApp or via callback.",
            ),
            (
                "How do I check a batch report?",
                "Enter the batch number on the Verify Batch page or open the QR link on the package.",
            ),
        ),
    ),
    "shipping-policy": StaticPage(
        title="Shipping policy",
        eyebrow="POLICY DRAFT",
        summary="The final delivery area, charges and time will be confirmed according to business operations.",
        sections=(
            (
                "Delivery area",
                "Enter your pincode at checkout to check serviceability and the available shipping option.",
            ),
            (
                "Charges and estimate",
                "The final shipping charge will appear in the checkout summary before you place the order.",
            ),
            ("Bulk orders", "Large bags, pallets or dealer orders may require a separate transport quotation."),
        ),
        review_notice="Professional legal and operational review required. Insert actual service areas, charges and timelines.",
    ),
    "returns-refunds": StaticPage(
        title="Returns, cancellations and refunds",
        eyebrow="POLICY DRAFT",
        summary="The final policy must match the actual product, transport and payment processes.",
        sections=(
            ("Cancellation", "The business must define a clear cancellation window before packing or dispatch."),
            (
                "Damaged or incorrect product",
                "Reporting time, required photos, replacement and support process will be confirmed before launch.",
            ),
            (
                "Refund",
                "The approved refund method and timeline will be published according to the final payment setup.",
            ),
        ),
        review_notice="Professional legal review required before publication as the final business policy.",
    ),
    "privacy": StaticPage(
        title="Privacy notice",
        eyebrow="PRIVACY DRAFT",
        summary="Information required for order delivery, customer support and account security is collected.",
        sections=(
            (
                "Information collected",
                "Order contact, delivery address, wholesale application, support request and security-event information.",
            ),
            (
                "Why it is used",
                "Order fulfilment, customer support, wholesale review, fraud prevention and legal obligations.",
            ),
            ("Your choices", "Optional marketing consent stays separate and is not selected by default."),
            (
                "Retention and rights",
                "The actual retention, deletion, correction and grievance process will be defined according to the final vendors.",
            ),
        ),
        review_notice="Qualified Indian privacy review required against actual vendors, retention and business processes.",
    ),
    "terms": StaticPage(
        title="Terms and conditions",
        eyebrow="TERMS DRAFT",
        summary="The final terms will match the seller identity, products, payment, delivery and dispute process.",
        sections=(
            (
                "Product information",
                "The approved label and the published product record will be the authoritative source for composition, dosage and precautions.",
            ),
            (
                "Orders",
                "An order may depend on stock, serviceability, payment verification and lawful sale conditions.",
            ),
            ("Wholesale", "Dealer prices and access are granted after business approval."),
        ),
        review_notice="Professional legal review required before production publication.",
    ),
    "farmer-solutions": StaticPage(
        title="Products for farms and commercial growers",
        eyebrow="FIELD-SIZE PACKS · HUMAN SUPPORT",
        summary="See published products according to crop, farm scale, application method and pack size.",
        sections=(
            ("Start with your crop and need", "Filter catalogue options by crop, category and current stock."),
            (
                "Bulk packs and transport",
                "Field-size packs may require a minimum quantity, a delivery district or a separate freight quote.",
            ),
            (
                "Not sure? Ask",
                "If soil, crop or dosage is unclear, use callback or WhatsApp support. The website will not generate unverified numbers.",
            ),
        ),
    ),
    "balcony-gardening": StaticPage(
        title="Balcony, terrace and kitchen gardening",
        eyebrow="SMALL PACKS · SIMPLE GUIDANCE",
        summary="Manageable packs and pot-oriented information for people growing plants at home.",
        sections=(
            (
                "Start with a small pack",
                "Choose the pack after checking plant type, pot size, storage and approved usage details.",
            ),
            (
                "Do not copy field dosages",
                "Applying field rates directly to a pot is not correct. Pot size and frequency are different.",
            ),
            ("Help is available", "If the right option is not clear, use the product finder, WhatsApp or a callback."),
        ),
    ),
    "knowledge-centre": StaticPage(
        title="Learn about soil, compost and product use",
        eyebrow="REVIEWED KNOWLEDGE",
        summary="Crop, soil and application guides will be published here after business review.",
        sections=(
            (
                "Soil basics",
                "Understand soil structure, organic matter, water retention and responsible nutrition in simple language.",
            ),
            (
                "Product differences",
                "See the difference between manure, compost, soil conditioner and other permitted categories.",
            ),
            (
                "Reviewed before publishing",
                "Every technical guide will record its author, reviewer, sources and review date.",
            ),
        ),
        review_notice="Replace demonstration learning content with reviewed articles before SEO publication.",
    ),
    "dosage-guides": StaticPage(
        title="Dosage and application guides",
        eyebrow="EXACT UNIT · APPROVED SOURCE",
        summary="The measure can change with the product, crop, area, pot size and application method.",
        sections=(
            (
                "Do not guess",
                "Field area, plant count, pot size, dilution and frequency are different bases. Never convert without an approved method.",
            ),
            (
                "Read the number and unit together",
                "Verified numbers and units stay the same on both the English and Kannada pages.",
            ),
            (
                "Ask when the detail is missing",
                "If a public dosage is not available, ask the team; the website will not invent numbers.",
            ),
        ),
    ),
    "payment-policy": StaticPage(
        title="Payment policy",
        eyebrow="POLICY DRAFT",
        summary="Enabled payment methods and the verification process will be shown clearly on the order page.",
        sections=(
            ("Cash on delivery", "COD may depend on the service area, order value and fulfilment policy."),
            (
                "Manual UPI",
                "After you submit the transaction reference, the payment stays pending until admin verification.",
            ),
            ("Online payment", "An online payment is marked paid only after server-side gateway verification."),
        ),
        review_notice="Professional operational and legal review required before production publication.",
    ),
    "cancellation-policy": StaticPage(
        title="Cancellation policy",
        eyebrow="POLICY DRAFT",
        summary="Cancellation will depend on the current packing and dispatch stage of the order.",
        sections=(
            ("Before packing", "The business must define a clear cancellation window."),
            (
                "After dispatch",
                "Return, refusal, transport charges and damaged-goods exceptions will be in the final policy.",
            ),
            ("Stock update", "Reserved stock of a cancelled order is added back to the exact batch."),
        ),
        review_notice="Professional legal and operational review required.",
    ),
    "disclaimer": StaticPage(
        title="Agricultural information disclaimer",
        eyebrow="RESPONSIBLE USE",
        summary="Website information is not a replacement for a verified product label, a soil test or qualified on-site advice.",
        sections=(
            (
                "Product details",
                "Composition, dosage and precautions come from the approved product record and source documents.",
            ),
            ("Lab reports", "A public result applies only to the identified sample and batch."),
            (
                "No guaranteed outcome",
                "Crop response depends on soil, water, weather, management and other conditions.",
            ),
        ),
    ),
    "accessibility": StaticPage(
        title="Accessibility statement",
        eyebrow="EASIER TO USE",
        summary="The website is designed to support keyboard use, reduced motion, readable contrast and low-bandwidth connections.",
        sections=(
            (
                "Current support",
                "Semantic headings, visible focus, labelled controls, skip links, reduced motion and responsive layouts.",
            ),
            (
                "Known limits",
                "Final Kannada content, screen-reader spot checks and production media alt text require human review.",
            ),
            ("Report a problem", "Send the page, device and problem details through the contact page."),
        ),
    ),
    "image-credits": StaticPage(
        title="Image credits and media licences",
        eyebrow="PHOTO TRANSPARENCY",
        summary="All bundled storefront, crop, and laboratory photography uses verified CC0, Public Domain, or Creative Commons open licences.",
        sections=(
            (
                "Soil testing laboratory",
                "Indian laboratory and soil testing photography via CDC Global India (CC BY 2.0) and Wikimedia Commons contributors (CC BY-SA 4.0), bundled locally in app/static/img/lab/.",
            ),
            (
                "Farm & plantation photography",
                "Open-licensed agricultural photography via Flickr / USDA / Openverse (CC BY 2.0 / Public Domain), bundled in media_seed/public/content/farm/.",
            ),
            (
                "Arecanut",
                "Wikimedia Commons contributor, CC BY-SA 4.0.",
            ),
            (
                "Coconut",
                "Wikimedia Commons, CC0 1.0 Public Domain.",
            ),
            (
                "Pomegranate",
                "Wikimedia Commons contributor, CC BY-SA 4.0.",
            ),
            (
                "Sugarcane",
                "Wikimedia Commons contributor, CC BY-SA 3.0.",
            ),
            (
                "Coffee",
                "Wikimedia Commons, CC0 1.0 Public Domain.",
            ),
        ),
    ),
}
