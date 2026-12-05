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
