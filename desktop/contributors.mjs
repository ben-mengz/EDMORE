// Who built each digital twin. Shown on the twin cards of Overview; the TEM card follows the microscope chosen under
// Twins & ports. Keep in step with docs/digital-twin.md and docs/cookbook/1-digital-twins.md.
export const twinContributors = Object.freeze({
  sem: ['Manish Kumar', 'Meng Zhao', 'Christoph T. Koch'],
  titan_3217: ['Hüseyin Çelik', 'Tolga Wagner', 'Manish Kumar', 'Meng Zhao', 'Christoph T. Koch'],
  talos_f200x: ['Manish Kumar', 'Meng Zhao', 'Jaqueline Leddin', 'Walid Hetaba', 'Christoph T. Koch'],
})

// The contributors of a twin card: 'sem', or 'tem' with the chosen TEM instrument.
export const contributorsOf = (twin, instrument = 'titan_3217') =>
  twin === 'sem' ? twinContributors.sem : (twinContributors[instrument] ?? twinContributors.titan_3217)

const twinNames = Object.freeze({
  titan_3217: 'TEM twin, Titan 300',
  talos_f200x: 'TEM twin, Talos F200X',
  sem: 'SEM twin, GeminiSEM 500',
})

// The app line of the About window (Meng's choice, 2026-12-11).
export const appContributors = () => ['Meng Zhao', 'Manish Kumar', 'Christoph T. Koch']

// The body of the About window: the app's author, then who built each twin.
export const aboutDetail = () => [
  `App: ${appContributors().join(', ')}`,
  '',
  ...Object.entries(twinNames).map(([id, name]) => `${name}: ${twinContributors[id].join(', ')}`),
  '',
  'A playground for the Microscopy Hackathon 3. Simulations only: it never drives a real microscope.',
].join('\n')
