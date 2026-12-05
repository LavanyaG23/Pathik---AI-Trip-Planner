/**
 * City guides for the prototype.
 *
 * This content is hand-written from general knowledge and cites Wikipedia/Wikivoyage pages that exist.
 * It is NOT reviewed by a local expert, and event dates, shops and opening hours must be confirmed
 * locally. The shape mirrors the planned `CityGuide` API contract (docs/city-guide.md); in production
 * the backend builds it from a reviewed knowledge base with citations.
 */

export interface GuideSource {
  title: string;
  url: string;
  /** Licence of the source text, for example "CC BY-SA 4.0". */
  license?: string;
}

export interface GuideItem {
  name: string;
  why: string;
  /** Where to find it, for shops and food. */
  area?: string;
  /** 1-based indexes into the guide's sources. */
  refs?: number[];
}

export interface GuideEvent {
  name: string;
  when: string;
  note: string;
  refs?: number[];
}

export interface CityGuide {
  id: string;
  city: string;
  aliases: string[];
  summary: string;
  famous_for: {
    textiles: GuideItem[];
    food: GuideItem[];
    architecture: GuideItem[];
    jewellery_and_crafts: GuideItem[];
  };
  history_and_faith: GuideItem[];
  eat: GuideItem[];
  shop: GuideItem[];
  events: GuideEvent[];
  tips: string[];
  sources: GuideSource[];
  /** "draft" (prototype), "limited" (short, unreviewed) or "ready" (reviewed). Set by the API. */
  status?: string;
  /** Who reviewed it, when the status is "ready". */
  review?: { reviewer: string | null; reviewedAt: string | null } | null;
  /** Items the server left out because they had no source. */
  droppedItems?: number;
}

const wp = (title: string, path: string): GuideSource => ({
  title: `${title} (Wikipedia)`,
  url: `https://en.wikipedia.org/wiki/${path}`,
});

const VARANASI: CityGuide = {
  id: "varanasi",
  city: "Varanasi",
  aliases: ["varanasi", "banaras", "benares", "kashi"],
  summary:
    "Varanasi, also called Kashi or Banaras, is one of India's most sacred cities. It sits on the Ganga and has long been a centre of pilgrimage, learning, music and silk weaving.",
  famous_for: {
    textiles: [
      {
        name: "Banarasi silk sarees and brocade",
        why: "Fine silk woven with gold or silver zari thread. Genuine Banarasi sarees and brocades carry a Geographical Indication (GI) protection.",
        refs: [2, 8],
      },
      {
        name: "Handloom versus powerloom",
        why: "Handloom pieces take far longer to make and cost more. Ask the seller which one you are buying.",
        refs: [2],
      },
    ],
    food: [
      {
        name: "Kachori-sabzi and jalebi",
        why: "A classic morning meal in the old-city lanes.",
        refs: [9],
      },
      {
        name: "Tamatar chaat and other chaats",
        why: "Spicy, tangy street chaat is a local favourite.",
      },
      {
        name: "Lassi in clay cups",
        why: "Thick lassi served in kulhads, often topped with malai.",
        refs: [10],
      },
      {
        name: "Malaiyo",
        why: "A light milk-foam dessert sold on winter mornings.",
      },
      {
        name: "Banarasi paan",
        why: "Betel-leaf paan is a long-standing after-meal tradition.",
      },
    ],
    architecture: [
      {
        name: "The ghats",
        why: "Long stairways down to the Ganga. Many of the present ghats date from the 18th century.",
        refs: [3],
      },
      {
        name: "Kashi Vishwanath Temple",
        why: "The present temple was built in the 18th century by Ahilyabai Holkar of Indore, and its spires are gold-plated.",
        refs: [4],
      },
      {
        name: "Sarnath",
        why: "A Buddhist site with the Dhamek Stupa and ruins from several ancient periods.",
        refs: [5],
      },
    ],
    jewellery_and_crafts: [
      {
        name: "Gulabi Meenakari",
        why: "Pink enamel work on silver and gold ornaments, a Varanasi speciality with GI protection.",
        refs: [11, 8],
      },
      {
        name: "Glass bead jewellery",
        why: "Hand-made glass beads are a Varanasi craft, also GI protected.",
        refs: [8],
      },
      {
        name: "Wooden lacquerware and toys",
        why: "Lacquered wooden toys and figures are another GI-protected local craft.",
        refs: [8],
      },
    ],
  },
  history_and_faith: [
    {
      name: "A city sacred to Hindus",
      why: "Kashi is celebrated in Puranic literature. The Kashi Khanda, a section traditionally associated with the Skanda Purana, is a long praise of the city.",
      refs: [6],
    },
    {
      name: "A Jyotirlinga of Shiva",
      why: "Kashi Vishwanath is regarded as one of the twelve Jyotirlinga shrines of Shiva.",
      refs: [4],
    },
    {
      name: "An ancient kingdom",
      why: "Kashi was an ancient kingdom, counted among the sixteen Mahajanapadas, and appears in epic literature.",
      refs: [12],
    },
    {
      name: "Liberation by the Ganga",
      why: "Many Hindus believe that bathing in the Ganga here, or dying in Kashi, brings moksha (liberation).",
      refs: [1],
    },
    {
      name: "Sarnath and Buddhism",
      why: "Sarnath, near Varanasi, is the site of the Buddha's first sermon.",
      refs: [5],
    },
    {
      name: "Jain tradition",
      why: "According to Jain tradition, Varanasi is the birthplace of Parshvanath, the 23rd Tirthankara.",
      refs: [1],
    },
    {
      name: "Music, poetry and learning",
      why: "The Banaras gharana is known for tabla and thumri. The poet-saints Kabir and Tulsidas are traditionally associated with the city, and Banaras Hindu University is a major institution.",
      refs: [7],
    },
  ],
  eat: [
    {
      name: "Kachori Gali",
      area: "Old city, near Kashi Vishwanath",
      why: "A lane known for kachori-sabzi and sweets.",
    },
    {
      name: "Kashi Chat Bhandar",
      area: "Godowlia",
      why: "A long-running chaat shop, known for tamatar chaat.",
    },
    {
      name: "Blue Lassi",
      area: "Old city",
      why: "A popular lassi shop with many flavours.",
    },
    {
      name: "Deena Chaat Bhandar",
      area: "Godowlia",
      why: "A well-known chaat stop.",
    },
  ],
  shop: [
    {
      name: "Vishwanath Gali",
      area: "Beside Kashi Vishwanath Temple",
      why: "A lane of sarees, bangles and handicrafts.",
    },
    {
      name: "Chowk and Godowlia markets",
      area: "Old city",
      why: "Busy markets for sarees, brocade and brassware.",
    },
    {
      name: "Thatheri Bazaar",
      area: "Old city",
      why: "Known for brass and copper utensils.",
    },
    {
      name: "A weavers' cluster or cooperative showroom",
      area: "Weaving neighbourhoods and showrooms",
      why: "See handloom work first-hand and compare prices before buying.",
    },
  ],
  events: [
    {
      name: "Ganga Aarti",
      when: "Every evening",
      note: "A ritual of lamps and chanting at the ghats, best known at Dashashwamedh Ghat. Timing follows sunset, so arrive early.",
    },
    {
      name: "Dev Deepawali",
      when: "Kartik Purnima, usually November",
      note: "The ghats are lit with thousands of lamps. The date follows the lunar calendar and changes each year.",
      refs: [13],
    },
    {
      name: "Maha Shivaratri",
      when: "February or March",
      note: "A major festival of Shiva with very large crowds at Kashi Vishwanath. The date changes each year.",
    },
  ],
  tips: [
    "Look for a silk mark or GI tag and buy from established showrooms. Prices vary a lot.",
    "Boat rides are quietest at sunrise; the evening aarti is crowded.",
    "Rules about phones and bags at the Vishwanath temple change, so check locally before you go.",
    "Dress modestly for temples.",
  ],
  sources: [
    wp("Varanasi", "Varanasi"),
    wp("Banarasi sari", "Banarasi_sari"),
    wp("Ghats in Varanasi", "Ghats_in_Varanasi"),
    wp("Kashi Vishwanath Temple", "Kashi_Vishwanath_Temple"),
    wp("Sarnath", "Sarnath"),
    wp("Skanda Purana", "Skanda_Purana"),
    wp("Benares gharana", "Banaras_Gharana"),
    wp("Geographical indications in India", "Geographical_indications_in_India"),
    wp("Kachori", "Kachori"),
    wp("Lassi", "Lassi"),
    wp("Meenakari", "Meenakari"),
    wp("Kashi Kingdom", "Kashi_Kingdom"),
    wp("Kartika Purnima (Dev Deepawali)", "Dev_Deepawali"),
    { title: "Varanasi (Wikivoyage)", url: "https://en.wikivoyage.org/wiki/Varanasi" },
  ],
};

const JAIPUR: CityGuide = {
  id: "jaipur",
  city: "Jaipur",
  aliases: ["jaipur", "pink city"],
  summary:
    "Jaipur, the Pink City, was planned in 1727 by Sawai Jai Singh II. It is known for forts and palaces, block-printed textiles, gems and jewellery, and Rajasthani food.",
  famous_for: {
    textiles: [
      {
        name: "Hand block printing",
        why: "Carved wooden blocks print patterns on cotton. The nearby villages of Sanganer and Bagru are known for it.",
        refs: [2, 3],
      },
      {
        name: "Bandhani and lehariya tie-dye",
        why: "Rajasthan's tie-dye traditions are widely sold in Jaipur's markets.",
        refs: [4],
      },
      {
        name: "Jaipuri razai quilts",
        why: "Very light cotton quilts, a popular souvenir.",
      },
    ],
    food: [
      {
        name: "Dal-bati-churma",
        why: "Baked wheat balls with lentils and a sweet crumble, a Rajasthani classic.",
        refs: [5],
      },
      {
        name: "Pyaaz kachori",
        why: "A crisp, spiced onion kachori eaten as a snack or breakfast.",
        refs: [6],
      },
      {
        name: "Ghewar",
        why: "A disc-shaped sweet, especially popular around the Teej festival.",
        refs: [7],
      },
      {
        name: "Laal maas and mirchi vada",
        why: "A fiery meat curry and a stuffed chilli fritter, both Rajasthani favourites.",
        refs: [8],
      },
    ],
    architecture: [
      {
        name: "A planned city",
        why: "Jaipur was laid out on a grid with Rajput design and Mughal influences. The old city is washed pink, a tradition linked to a royal visit in 1876.",
        refs: [1],
      },
      {
        name: "Hawa Mahal",
        why: "A 1799 palace façade with hundreds of small windows.",
        refs: [9],
      },
      {
        name: "Jantar Mantar",
        why: "An 18th-century astronomical observatory, a UNESCO World Heritage Site.",
        refs: [10],
      },
      {
        name: "Amber Fort",
        why: "A hilltop fort-palace of the Kachwaha dynasty, part of the UNESCO-listed Hill Forts of Rajasthan.",
        refs: [11],
      },
    ],
    jewellery_and_crafts: [
      {
        name: "Kundan and meenakari jewellery",
        why: "Gold with set stones (kundan) and coloured enamel (meenakari) are classic Jaipur styles.",
        refs: [12, 13],
      },
      {
        name: "Gemstones",
        why: "Jaipur is a major centre for cutting and trading coloured gemstones. Buy only with a certificate.",
      },
      {
        name: "Lac bangles",
        why: "Colourful bangles made from lac, sold in the old-city bazaars.",
      },
      {
        name: "Blue pottery",
        why: "A glazed ceramic with cobalt-blue patterns, closely identified with Jaipur.",
      },
      {
        name: "Mojari (jutti) shoes",
        why: "Hand-crafted leather shoes, a popular buy.",
        refs: [14],
      },
    ],
  },
  history_and_faith: [
    {
      name: "A young capital",
      why: "Founded in 1727, Jaipur succeeded Amber as the Kachwaha capital. As an 18th-century planned city it has no ancient scriptural references of its own; older sacred sites nearby draw on earlier traditions.",
      refs: [1],
    },
    {
      name: "Govind Dev Ji Temple",
      why: "A Krishna temple in the City Palace area, central to the city's devotional life.",
      refs: [15],
    },
    {
      name: "Galta Ji",
      why: "An old pilgrimage complex in the hills, with sacred water tanks, associated with the sage Galav.",
      refs: [16],
    },
    {
      name: "Shila Devi at Amber",
      why: "The goddess Shila Devi is the Kachwaha family's patron deity, worshipped at a temple in Amber Fort.",
      refs: [11],
    },
  ],
  eat: [
    {
      name: "Laxmi Misthan Bhandar (LMB)",
      area: "Johari Bazaar",
      why: "A heritage sweet and snack shop, known for ghewar and Rajasthani sweets.",
    },
    {
      name: "Rawat Mishthan Bhandar",
      area: "Sindhi Camp area",
      why: "Known for pyaaz kachori and mawa kachori.",
    },
    {
      name: "Lassiwala",
      area: "MI Road",
      why: "A famous lassi shop serving clay cups.",
    },
    {
      name: "Masala Chowk",
      area: "Ram Niwas Bagh",
      why: "A food court with many Rajasthani street-food stalls.",
    },
  ],
  shop: [
    {
      name: "Johari Bazaar",
      area: "Old city",
      why: "Jewellery, gemstones and textiles.",
    },
    {
      name: "Bapu Bazaar",
      area: "Old city",
      why: "Juttis, bandhani, textiles and souvenirs.",
    },
    {
      name: "Tripolia Bazaar",
      area: "Old city",
      why: "Lac bangles, brassware and utensils.",
    },
    {
      name: "Sanganer",
      area: "About 15 km south of the centre",
      why: "Block-printing workshops where you can watch the craft.",
      refs: [3],
    },
    {
      name: "Anokhi Museum of Hand Printing",
      area: "Amber",
      why: "A museum about hand block printing, useful before you buy.",
    },
    {
      name: "Rajasthali emporium",
      area: "Central Jaipur",
      why: "A state-run handicraft store, handy for fixed prices and authenticity.",
    },
  ],
  events: [
    {
      name: "Jaipur Literature Festival",
      when: "Usually January",
      note: "A large annual literature festival. Dates and venues change each year.",
      refs: [17],
    },
    {
      name: "Makar Sankranti kite flying",
      when: "Around 14 January",
      note: "Rooftops fill with kite flyers.",
      refs: [18],
    },
    {
      name: "Gangaur",
      when: "March or April",
      note: "A festival with processions honouring Gauri. The date follows the lunar calendar.",
      refs: [19],
    },
    {
      name: "Teej",
      when: "Monsoon (July or August)",
      note: "Festive processions and sweets such as ghewar. The date follows the lunar calendar.",
      refs: [7],
    },
  ],
  tips: [
    "Ask whether a print is hand block printed or screen printed, and compare prices in more than one shop.",
    "Buy gemstones and silver jewellery only with a certificate or from a trusted seller.",
    "Many old-city markets close on certain days, often Sunday. Check before you go.",
    "Start forts early to beat the heat and the crowds.",
  ],
  sources: [
    wp("Jaipur", "Jaipur"),
    wp("Woodblock printing", "Woodblock_printing"),
    wp("Sanganer", "Sanganer"),
    wp("Bandhani", "Bandhani"),
    wp("Dal bati", "Dal_bati"),
    wp("Kachori", "Kachori"),
    wp("Teej", "Teej"),
    wp("Rajasthani cuisine", "Rajasthani_cuisine"),
    wp("Hawa Mahal", "Hawa_Mahal"),
    wp("Jantar Mantar, Jaipur", "Jantar_Mantar,_Jaipur"),
    wp("Amber Fort", "Amer_Fort"),
    wp("Kundan", "Kundan"),
    wp("Meenakari", "Meenakari"),
    wp("Jutti", "Jutti"),
    wp("Govind Dev Ji Temple", "Govind_Dev_Ji_Temple"),
    wp("Galtaji", "Galtaji"),
    wp("Jaipur Literature Festival", "Jaipur_Literature_Festival"),
    wp("Makar Sankranti", "Makar_Sankranti"),
    wp("Gangaur", "Gangaur"),
    { title: "Jaipur (Wikivoyage)", url: "https://en.wikivoyage.org/wiki/Jaipur" },
  ],
};

export const GUIDES: Record<string, CityGuide> = {
  varanasi: VARANASI,
  jaipur: JAIPUR,
};

interface ApiItem {
  name: string;
  why: string;
  area?: string | null;
  citations: string[];
}

const refsOf = (citations: string[]) =>
  citations.map((c) => Number(c.slice(1))).filter((n) => Number.isInteger(n));
const fromItems = (items: ApiItem[]): GuideItem[] =>
  items.map((i) => ({ name: i.name, why: i.why, area: i.area ?? undefined, refs: refsOf(i.citations) }));

/**
 * Replaces a built-in prototype guide with the one the API serves. The API guide is the source of
 * truth: every item cites a source, and anything that could not be sourced has been left out.
 */
export function applyApiGuide(raw: Record<string, unknown>): void {
  const g = raw as unknown as {
    id: string;
    city: string;
    aliases: string[];
    summary: string;
    status: string;
    review?: { reviewed: boolean; reviewer: string | null; reviewed_at: string | null };
    dropped_items: number;
    famous_for: Record<"textiles" | "food" | "architecture" | "jewellery_and_crafts", ApiItem[]>;
    history_and_faith: ApiItem[];
    eat: ApiItem[];
    shop: ApiItem[];
    events: { name: string; when: string; note: string; citations: string[] }[];
    tips: string[];
    citations: { id: string; title: string; url: string; license?: string | null }[];
  };
  GUIDES[g.id] = {
    id: g.id,
    city: g.city,
    aliases: g.aliases,
    summary: g.summary,
    status: g.status,
    review: g.review?.reviewed
      ? { reviewer: g.review.reviewer, reviewedAt: g.review.reviewed_at }
      : null,
    droppedItems: g.dropped_items,
    famous_for: {
      textiles: fromItems(g.famous_for.textiles),
      food: fromItems(g.famous_for.food),
      architecture: fromItems(g.famous_for.architecture),
      jewellery_and_crafts: fromItems(g.famous_for.jewellery_and_crafts),
    },
    history_and_faith: fromItems(g.history_and_faith),
    eat: fromItems(g.eat),
    shop: fromItems(g.shop),
    events: g.events.map((e) => ({ name: e.name, when: e.when, note: e.note, refs: refsOf(e.citations) })),
    tips: g.tips,
    sources: g.citations.map((c) => ({ title: c.title, url: c.url, license: c.license ?? undefined })),
  };
}

/** Finds a guide for a place name such as "Banaras" or "Jaipur". */
export function findGuide(name: string): CityGuide | null {
  const needle = name.trim().toLowerCase();
  if (!needle) return null;
  return (
    Object.values(GUIDES).find((g) => g.aliases.some((a) => needle === a || needle.includes(a))) ??
    null
  );
}

/** Guide ids for every city named in text. */
export function guidesInText(text: string): CityGuide[] {
  const lower = text.toLowerCase();
  return Object.values(GUIDES).filter((g) =>
    g.aliases.some((a) => new RegExp(`\\b${a}\\b`).test(lower)),
  );
}

/** A short chat answer assembled from a guide. */
export function guideSummaryText(guide: CityGuide): string {
  const names = (items: { name: string }[], n: number) =>
    items
      .slice(0, n)
      .map((i) => i.name)
      .join(", ");
  const f = guide.famous_for;
  return [
    guide.summary,
    `• Textiles: ${names(f.textiles, 2)}`,
    `• Food: ${names(f.food, 3)}`,
    `• Architecture: ${names(f.architecture, 3)}`,
    `• Jewellery and crafts: ${names(f.jewellery_and_crafts, 3)}`,
    `• Where to eat: ${names(guide.eat, 3)}`,
    `• Where to shop: ${names(guide.shop, 3)}`,
    `• Festivals and events: ${names(guide.events, 3)}`,
    "This guide is prototype content that has not been reviewed by a local expert. Event dates change every year and shops can change, so confirm locally. Open the Guide tab for history, faith and sources.",
  ].join("\n");
}
