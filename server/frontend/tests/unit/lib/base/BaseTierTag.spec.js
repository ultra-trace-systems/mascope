import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

import BaseTierTag from '@/lib/base/BaseTierTag.vue'

// The confidence chip every assignment surface renders. Its `source` is normally
// which stage won the peak, and a line of hover text is the right weight for
// that. A curated row is the exception: there the source is a PERSON, which is
// the least guessable thing about the row and the one a reader scanning a ledger
// has to be able to see without hovering every line.

const mountTag = (props) =>
  mount(BaseTierTag, {
    props,
    global: {
      stubs: {
        Tag: {
          props: ['value'],
          // As PrimeVue's Tag: a default slot stands in for its label.
          template: '<span class="tag"><slot name="icon" /><slot>{{ value }}</slot></span>'
        }
      },
      directives: {
        tooltip: { mounted: (el, binding) => el.setAttribute('data-tooltip', binding.value ?? '') }
      }
    }
  })

describe('BaseTierTag manual mark', () => {
  it('marks a row a person decided', () => {
    const wrapper = mountTag({ tier: 'candidate', evidence: 0.62, source: 'manual' })

    expect(wrapper.find('[data-testid="manual-mark"]').exists()).toBe(true)
  })

  // Where a level chip follows, the caller draws the hand after it. The hover
  // still says it, and a stripped row's eraser is the chip's either way.
  it('leaves the hand to a caller that draws it, and keeps its hover', () => {
    const wrapper = mountTag({ tier: 'candidate', source: 'manual', showHand: false })
    expect(wrapper.find('[data-testid="manual-mark"]').exists()).toBe(false)
    expect(wrapper.vm.autoTooltip).toContain('Assigned by hand')

    const stripped = mountTag({ tier: 'unassigned', source: 'manual', showHand: false })
    expect(stripped.find('[data-testid="demoted-mark"]').exists()).toBe(true)
  })

  // Nobody assigned the peak of a line its M0's edit claimed.
  it('says on hover that a claimed line was claimed', () => {
    const wrapper = mountTag({ tier: 'candidate', source: 'manual', claimed: true })
    expect(wrapper.vm.autoTooltip).toContain(
      'Claimed when its M0 was assigned by hand; the next assignment run supersedes this'
    )
    expect(wrapper.vm.autoTooltip).not.toContain('Assigned by hand')
  })

  it("leaves the engine's own sources unmarked", () => {
    for (const source of ['database', 'untargeted', null]) {
      const wrapper = mountTag({ tier: 'assigned', source })
      expect(wrapper.find('[data-testid="manual-mark"]').exists()).toBe(false)
    }
  })

  // The mark is additional to the tier, not a tier of its own: a curated row
  // still carries whatever tier its evidence earns under the run's bands, and
  // the chip has to keep saying so.
  it('keeps showing the tier it was given', () => {
    const wrapper = mountTag({ tier: 'assigned', evidence: 0.91, source: 'manual' })

    expect(wrapper.find('.tag').text()).toBe('assigned')
  })

  // A percentage beside the tier reads as the chance the assignment is right,
  // which the evidence is not. The chip names the tier; the hover text gives
  // the evidence it was banded on, named as the product it is.
  it('names the tier alone, and the evidence on hover as what it is', () => {
    const wrapper = mountTag({ tier: 'below_assignability', evidence: 0.38 })

    expect(wrapper.find('.tag').text()).toBe('below')
    expect(wrapper.vm.autoTooltip).toContain('Evidence 38% (fit × plausibility)')
  })

  // A tier that was not derived from a single number carries no number. The
  // batch ledger's consensus tier is a weighted vote over member tiers, so it
  // passes none rather than borrowing one.
  it('shows the tier alone when it was given no evidence', () => {
    const wrapper = mountTag({ tier: 'assigned' })

    expect(wrapper.find('.tag').text()).toBe('assigned')
    expect(wrapper.vm.autoTooltip).not.toContain('Evidence')
  })

  it('explains in hover text that the next run supersedes it', () => {
    const wrapper = mountTag({ tier: 'candidate', source: 'manual' })

    expect(wrapper.vm.autoTooltip).toContain('Assigned by hand')
    expect(wrapper.vm.autoTooltip).toContain('the next assignment run supersedes this')
  })

  // Hover says what the tier means, and where the row came from in words a
  // reader knows rather than as the stage's key.
  it('says what the tier means and how the row was found', () => {
    const wrapper = mountTag({ tier: 'candidate', evidence: 0.52, source: 'untargeted' })

    expect(wrapper.vm.autoTooltip).toBe(
      [
        'Candidate: a plausible formula with weaker support',
        'Evidence 52% (fit × plausibility)',
        'Found by the formula search'
      ].join('\n')
    )
  })

  it('says an isotopologue holds the tier of its M0', () => {
    const wrapper = mountTag({ tier: 'assigned', source: 'database', role: 'iso_child' })

    expect(wrapper.vm.autoTooltip).toBe(
      [
        'Assigned: strong evidence for this formula',
        'Matched from a target or reference list',
        'An isotopologue: it holds the tier of its M0'
      ].join('\n')
    )
  })

  // A curated row still gets the hand at any tier its fit earns, including the
  // bottom one: choosing a formula that fits badly is a choice.
  it('keeps the hand on a hand-assigned row that fits badly', () => {
    const wrapper = mountTag({ tier: 'below_assignability', evidence: 0.1, source: 'manual' })

    expect(wrapper.find('[data-testid="manual-mark"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="demoted-mark"]').exists()).toBe(false)
  })

  // What holds the tier down is on the chip's own hover too, not only on its
  // mark's (MAS-1296).
  it('names the cap on its own hover', () => {
    const cap = {
      label: 'Held down by: one peak only',
      tooltip: 'Held at candidate: one peak only'
    }
    const wrapper = mountTag({ tier: 'candidate', evidence: 0.9, cap })
    expect(wrapper.vm.autoTooltip.split('\n').at(-1)).toBe('Held at candidate: one peak only')
    expect(mountTag({ tier: 'candidate', evidence: 0.9 }).vm.autoTooltip).not.toContain('Held')
  })

  // A caller-supplied tooltip still wins outright, as it did before.
  it('yields to an explicit tooltip', () => {
    const wrapper = mountTag({ tier: 'candidate', source: 'manual', tooltip: 'say this instead' })

    expect(wrapper.vm.autoTooltip).toBe('say this instead')
  })
})

// Curating a peak also strips the isotopologues of the M0 the peak
// stops being, and the backend leaves source = 'manual' on each stripped row
// so the ledger's source filter shows the whole footprint of one override. Those
// rows are a person's doing without anyone having chosen a formula for them -
// they carry no formula at all - so they must not wear the mark or the sentence
// that says someone did.
describe('BaseTierTag demoted mark', () => {
  const demoted = { tier: 'unassigned', source: 'manual' }

  it('does not claim a person chose the formula of a row with none', () => {
    const wrapper = mountTag(demoted)

    expect(wrapper.find('[data-testid="manual-mark"]').exists()).toBe(false)
    expect(wrapper.vm.autoTooltip).not.toContain('Assigned by hand')
  })

  // Marked rather than left bare: without a mark the row is indistinguishable
  // from a peak the engine simply never proposed anything for, which is the
  // wrong answer for the person looking for where their assignment went.
  it('still marks it as something a person caused', () => {
    const wrapper = mountTag(demoted)

    expect(wrapper.find('[data-testid="demoted-mark"]').exists()).toBe(true)
    expect(wrapper.vm.autoTooltip).toContain('Unassigned when its M0 was reassigned by hand')
    expect(wrapper.vm.autoTooltip).toContain('the next assignment run supersedes this')
  })

  // The chip's own label comes from the bucketed tier, so the mark is decided on
  // the same bucketed value: a row whose tier this build does not recognise
  // renders as "unassigned", and a hand beside a chip reading Unassigned is the
  // exact contradiction this mark exists to avoid.
  it('agrees with the label when the tier is one this build does not know', () => {
    const wrapper = mountTag({ tier: 'identified_v0', source: 'manual' })

    expect(wrapper.find('.tag').text()).toContain('unassigned')
    expect(wrapper.find('[data-testid="demoted-mark"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="manual-mark"]').exists()).toBe(false)
  })

  // An unassigned peak the engine never proposed anything for is nobody's
  // decision, so neither mark belongs on it.
  it('leaves an unassigned row the engine produced unmarked', () => {
    for (const source of ['database', 'untargeted', null]) {
      const wrapper = mountTag({ tier: 'unassigned', source })
      expect(wrapper.find('[data-testid="demoted-mark"]').exists(), String(source)).toBe(false)
      expect(wrapper.find('[data-testid="manual-mark"]').exists(), String(source)).toBe(false)
    }
  })
})

// A reagent or artifact peak is accounted for by what made it. Its row sits at
// tier `unassigned` because no compound was assigned, and a chip saying so would
// read as a peak nothing explained - so the role is the chip.
describe('BaseTierTag reagent and artifact peaks', () => {
  const roleIcon = (wrapper) => wrapper.find('.role-icon')

  it('shows the role in place of the tier, with no evidence', () => {
    for (const role of ['reagent', 'artifact']) {
      const wrapper = mountTag({ tier: 'unassigned', evidence: 0.5, role, source: role })

      expect(wrapper.find('.tag').text()).toBe(role)
      expect(wrapper.find('.tag').text()).not.toContain('unassigned')
      // The chip is the role, so no second mark repeats it, and it wears no
      // dot: a dot is a tier's face.
      expect(roleIcon(wrapper).exists()).toBe(false)
      expect(wrapper.find('[data-testid="tier-dot"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="role-chip"]').exists()).toBe(true)
    }
  })

  // The class is what colours the chip: the role's own colour, the spectrum's,
  // rather than the recessive dashed style an unassigned chip wears.
  it("wears the role's class, not the tier's", () => {
    for (const role of ['reagent', 'artifact']) {
      const classes = mountTag({ tier: 'unassigned', role }).find('.tag').classes()

      expect(classes).toEqual(expect.arrayContaining(['role', role]))
      expect(classes).not.toContain('tier')
      expect(classes).not.toContain('unassigned')
    }
    const tier = mountTag({ tier: 'unassigned', role: 'unassigned' }).find('.tag').classes()
    expect(tier).toEqual(expect.arrayContaining(['tier', 'unassigned']))
    expect(tier).not.toContain('role')
  })

  it('says what made the peak, and that it is not counted as a compound', () => {
    const reagent = mountTag({ tier: 'unassigned', role: 'reagent', source: 'reagent' })
    expect(reagent.vm.autoTooltip).toBe(
      [
        'Reagent: an ion made by the ionization source, from its reagent, the air or its calibrant, or by fragmenting an analyte',
        "Counted separately from the sample's compounds"
      ].join('\n')
    )

    const artifact = mountTag({ tier: 'unassigned', role: 'artifact' })
    expect(artifact.vm.autoTooltip).toBe(
      [
        'Artifact: a ringing side lobe of a very intense neighbouring peak',
        "Counted separately from the sample's compounds"
      ].join('\n')
    )
  })

  it('keeps the tier on an isotopologue, marked as one', () => {
    const wrapper = mountTag({ tier: 'assigned', evidence: 0.9, role: 'iso_child' })

    expect(wrapper.find('.tag').text()).toContain('assigned')
    expect(roleIcon(wrapper).exists()).toBe(true)
  })

  it('leaves a monoisotopic row and an unknown role on their tier', () => {
    for (const role of ['M0', 'unassigned', 'constructor', null]) {
      const wrapper = mountTag({ tier: 'candidate', role })
      expect(wrapper.find('.tag').text(), String(role)).toBe('candidate')
    }
  })

  it('yields to an explicit tooltip here too', () => {
    const wrapper = mountTag({ tier: 'unassigned', role: 'reagent', tooltip: 'say this' })
    expect(wrapper.vm.autoTooltip).toBe('say this')
  })
})

// The tier's face is a dot, not a glyph: a glyph is a reading's
// (lib/evidence/marks.js), and the tiers' seal-check, half circle and minus
// circle were each a second meaning of a mark.
describe('BaseTierTag faces', () => {
  const dotOf = (wrapper) => wrapper.find('[data-testid="tier-dot"]')

  it('draws each tier as a dot of its own, and no glyph', () => {
    const faces = {
      assigned: 'filled',
      candidate: 'half',
      below_assignability: 'ring',
      unassigned: 'dashed'
    }
    for (const [tier, dot] of Object.entries(faces)) {
      const wrapper = mountTag({ tier })
      expect(dotOf(wrapper).attributes('data-dot'), tier).toBe(dot)
      expect(dotOf(wrapper).classes(), tier).toEqual(['tier-dot', dot])
      expect(wrapper.find('.tag [class*="ph-"]').exists(), tier).toBe(false)
    }
  })

  // The bucketed tier, as the label: a tier this build does not know reads
  // "unassigned", and its face must not say anything else.
  it('draws an unknown tier as the dashed ring its label names', () => {
    const wrapper = mountTag({ tier: 'identified_v0' })
    expect(dotOf(wrapper).attributes('data-dot')).toBe('dashed')
    expect(wrapper.find('.tag').classes()).toEqual(expect.arrayContaining(['tier', 'unassigned']))
  })

  // Every colour the chip draws is a token: the tiers' through the Tag's
  // severity, the roles' through --role-reagent, the hand through the text
  // colour. A hex or rgb() literal is a colour that reads on one ground only.
  it('hard-codes no colour', () => {
    const source = readFileSync(
      join(import.meta.dirname, '..', '..', '..', '..', 'src', 'lib', 'base', 'BaseTierTag.vue'),
      'utf8'
    )
    const style = source.slice(source.indexOf('<style'))
    expect(style).not.toMatch(/#[0-9a-f]{3,8}\b/i)
    expect(style).not.toMatch(/\brgba?\(|\bhsla?\(/)
    expect(style).toMatch(/\.role \{[^}]*color: var\(--role-reagent\)/)
    // The hand is a person's act: the text colour, never the accent.
    expect(style).toMatch(/\.manual-icon \{[^}]*color: var\(--p-text-color\)/)
    expect(style).not.toMatch(/--p-primary-color/)
  })
})

// The capping reason, as a mark on the chip (docs/dev/assignment_ledger_and_card.md,
// section 3.2), and the engine's own tier, outlined beside it.
describe('BaseTierTag cap and outline', () => {
  it('marks the tier its cap holds, inside the chip after its word', () => {
    const wrapper = mountTag({
      tier: 'candidate',
      cap: { label: 'one peak only', tooltip: 'Holds this row at candidate' }
    })
    const tag = wrapper.find('.tag')
    const mark = tag.find('[data-testid="tier-reason-mark"]')
    expect(mark.attributes('aria-label')).toBe('one peak only')
    expect(mark.attributes('data-tooltip')).toBe('Holds this row at candidate')
    expect(mark.classes()).toContain('ph-arrow-down')
    expect(tag.find('.p-tag-label').text()).toBe('candidate')
  })

  it('draws no cap mark where nothing holds the tier, and none on a role chip', () => {
    expect(mountTag({ tier: 'assigned' }).find('[data-testid="tier-reason-mark"]').exists()).toBe(
      false
    )
    const role = mountTag({ tier: 'unassigned', role: 'reagent', cap: { label: 'x' } })
    expect(role.find('[data-testid="tier-reason-mark"]').exists()).toBe(false)
  })

  it('outlines a second reading of the tier', () => {
    expect(mountTag({ tier: 'candidate', outlined: true }).classes()).toContain('outlined')
    expect(mountTag({ tier: 'candidate' }).classes()).not.toContain('outlined')
  })
})

// The narrow ledger shows a tier chip's dot alone, hiding its word from sight
// by the `tier-word` class (lib/ledger/narrow.css). The word stays in the chip,
// its accessible name, and the hover names the tier first. A role chip has no
// dot, so its word is no `tier-word` and stays at every width.
describe('BaseTierTag word', () => {
  it.each(['assigned', 'candidate', 'below_assignability', 'unassigned'])(
    'marks the word of a %s chip, which stays its text',
    (tier) => {
      const wrapper = mountTag({ tier, cap: { label: 'one peak only', tooltip: 'Held' } })
      const word = wrapper.find('.tier-word')
      expect(word.exists()).toBe(true)
      expect(word.attributes('aria-hidden')).toBeUndefined()
      expect(wrapper.find('.tag').text()).toBe(word.text())
      const name = word.text()
      expect(wrapper.find('.tier-tag').attributes('data-tooltip').toLowerCase()).toMatch(
        new RegExp(`^${name}`)
      )
    }
  )

  it('leaves a role chip its word', () => {
    const wrapper = mountTag({ tier: 'unassigned', role: 'reagent' })
    expect(wrapper.find('.tier-word').exists()).toBe(false)
    expect(wrapper.find('[data-testid="role-chip"]').text()).toBe('reagent')
  })
})
