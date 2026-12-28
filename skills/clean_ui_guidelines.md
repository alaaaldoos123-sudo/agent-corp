---
slug: clean_ui_guidelines
name: Clean UI Guidelines
description: Practical engineering checklist for building accessible, responsive, high-clarity React + Tailwind user interfaces.
version: 1.0.0
tags:
  - ui
  - frontend
  - accessibility
  - react
  - tailwind
---

# Clean UI Guidelines Checklist

Follow this checklist whenever designing, building, or reviewing user interfaces.

## 1. Visual Hierarchy & Layout
- [ ] Establish one clear primary action and focal point per view.
- [ ] Use a consistent spacing scale (`4px`/`8px` rhythm via Tailwind spacing utilities) instead of arbitrary pixel offsets.
- [ ] Group related information with subtle borders, elevation, or whitespace rather than excessive boxes-inside-boxes.
- [ ] Keep line lengths readable (roughly `55–75ch`) for prose and descriptions.

## 2. Typography & Color
- [ ] Maintain a restrained type scale (page title, section header, body, metadata/label) with clear weight contrast.
- [ ] Reserve saturated accent colors for status indicators, interactive controls, and key metrics.
- [ ] Use semantic color pairs consistently (success/green, warning/amber, error/red, neutral/slate).
- [ ] Ensure text meets **WCAG AA contrast** (`>= 4.5:1` for body text, `>= 3:1` for large text and UI boundaries).

## 3. Accessibility (a11y)
- [ ] Use semantic HTML elements (`<header>`, `<main>`, `<nav>`, `<section>`, `<button>`) instead of clickable `<div>` tags.
- [ ] Provide visible focus rings (`focus-visible:outline` or `focus-visible:ring`) on all interactive controls.
- [ ] Associate every form input with an explicit `<label>` or `aria-label`.
- [ ] Communicate status using text or icons in addition to color (never color alone).
- [ ] Verify keyboard navigation (`Tab`, `Enter`, `Space`, `Escape`) works for expandable sections and modals.

## 4. Interactive States & Resilience
- [ ] Explicitly design **loading**, **empty**, **error**, and **offline/disconnected** states for every async view.
- [ ] Disable or debounce action triggers while requests are in flight to prevent duplicate submissions.
- [ ] Show actionable error messages explaining what failed and how the user can recover.

## 5. Responsive & Component Architecture
- [ ] Build mobile-first responsive layouts using CSS Grid/Flexbox (`grid-cols-1 md:grid-cols-2 xl:grid-cols-3`).
- [ ] Keep components focused and composable; extract reusable primitives and typed API helpers into `src/lib/` or `src/components/`.
- [ ] Avoid leaking raw backend error payloads or `any` types into UI components.
