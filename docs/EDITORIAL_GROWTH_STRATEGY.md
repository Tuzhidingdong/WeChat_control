# Aequo-oriented editorial and growth strategy

## Primary objective
The WeChat channel is an acquisition channel for https://www.aequoai.com/. Optimize for qualified visits and relevant inquiries from researchers, R&D teams, and technical decision-makers—not raw impressions or generic AI-news volume.

## Audience
- Researchers in chemistry, materials, energy, and environmental science.
- Computational and experimental groups that need stronger data, modeling, or validation workflows.
- R&D teams evaluating scientific machine learning, computational chemistry, and multiscale simulation.
- Organizations exploring domain-specific AI agents for research and development.

## Editorial pillars
1. Scientific agents and AI for Science.
2. Computational chemistry and atomistic simulation.
3. Multiscale simulation and materials computation.
4. Scientific machine learning and materials informatics.
5. Research data processing, literature evidence, and reproducible analysis.
6. Literature synthesis and scientific manuscript workflows.
7. Industrial R&D and technology translation.

The taxonomy is configurable in config/editorial.json. Examples are maintained in config/editorial.example.json.

## Selection policy
Website relevance and audience fit are first-class ranking signals. A candidate must clear the configurable minimum website-relevance threshold. A trending story is not automatically suitable. Prefer stories that illuminate a real scientific question, method choice, validation challenge, or R&D decision. Do not lower the threshold merely to fill a daily quota.

## Article formats
- Research signal: explain a new paper, benchmark, dataset, or method and its limitations.
- Method explainer: when a computational or data-analysis method is useful, its assumptions, and failure modes.
- Workflow teardown: show a reproducible research workflow from source data to validated result.
- Problem-led analysis: start from a practical research bottleneck and compare credible solution paths.
- Technology-to-application: connect a validated technical development to a materials, chemistry, energy, or environmental problem.

Most articles should be independently useful even if the reader never visits the website. Avoid turning every article into a company announcement.

## Conversion design
Each article may include one restrained, topic-matched CTA to Aequo. Use the configured CTA URL and UTM parameters. Prefer a contextual invitation over a generic click prompt. Do not invent service offerings, client names, case studies, performance claims, or product capabilities. If a relevant landing page is not confirmed, link to the homepage rather than guessing a URL path.

## Measurement loop
Track article pillar and UTM content, WeChat reads and original-link clicks, website referral sessions, engaged sessions, inquiry/contact conversions, and topic-to-qualified-inquiry rate. Adjust pillar weights based on qualified traffic and inquiry quality, not clicks alone.

## Editorial quality gates
1. Clear target reader and worthwhile question.
2. Explicit Aequo relevance in the internal brief.
3. Primary-source support for material claims where possible.
4. Original explanation, not a translated news digest.
5. Topic-matched CTA without unsupported promises.
6. Article remains useful without the CTA.
