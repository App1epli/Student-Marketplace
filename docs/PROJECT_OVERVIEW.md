# Project aim and objectives

Students looking for affordable textbooks, electronics and dorm supplies need a way to find available items and coordinate pickup. Student Marketplace provides a searchable catalog and lets students publish listings, contact sellers and track purchases. Administrators review reports submitted about conversations.

## Aim

Make it easier for students to find, sell, reserve and purchase affordable items through a marketplace focused on campus needs.

## Objectives

| Objective | How to demonstrate it |
|---|---|
| Help buyers find relevant listings | Search the catalog and narrow results by category, price, condition or availability. |
| Support the listing and purchase lifecycle | Publish and edit a listing, then use a second account to reserve it or complete simulated checkout. Show the resulting receipt or order. |
| Support three interface languages | Switch among Kazakh, Russian and English. Refresh the page and verify the selected interface language is retained. |
| Support communication and moderation | Start a listing conversation, submit a report and review it from the administrator dashboard. |
| Make the demo reproducible | Initialize a clean PostgreSQL database with sample records and run the tests, asset build and HTTP smoke checks. |

The project models payment and order flows for an academic demonstration. The current registration flow accepts email and password and does not verify university enrollment.

- [Competitor analysis and SWOT](COMPETITOR_ANALYSIS.md)
- [Use-case diagram](use-cases.puml)
- [Entity–relationship diagram](entity-relationship.puml)
