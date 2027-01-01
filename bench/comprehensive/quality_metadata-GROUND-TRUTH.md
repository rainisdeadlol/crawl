# quality_metadata ground truth — WCXB-dev smoke pages (PRELIMINARY)

n = 30 pages: dev file ids 0001..0030 (the first 30 by id, the same selection
`suites/quality_metadata.py --smoke` scores). Labeled 2026-12-27 by reading each
page's own HTML (head + main content); not copied from the dataset's ground
truth. One table per field. An empty label cell means the page declares no
value.

Labeling rules:
- title: the page's headline — the first `<h1>` when it is a single
  self-contained headline, otherwise the `<title>` tag minus an obvious
  "| Site Name" suffix.
- author: the person the page attributes the content to (visible byline, else
  `meta[name=author]`, else the JSON-LD author). Corporate-only bylines are
  written as declared. Social `twitter:*` card data is ignored: it can be
  stale (0016's card says Sudeep Srivastava, the page says Chirag Bhardwaj).
- date: the date the page presents as its publication/update date (visible
  "Published/Updated/Last updated", else `article:published_time`, else
  JSON-LD `datePublished`, else `dateModified`).
- description: `meta[name=description]` when present, else
  `meta[property=og:description]`.
- language: the `html lang` attribute.
- json_ld: "yes" if the page has an `application/ld+json` script block,
  else "no". This is presence, not parseability: 0019's block is malformed
  JSON (an unescaped newline inside a string) and the port skips it, which
  the metric reports as a disagreement.
- opengraph: "yes" if the page has any `og:*` meta, else "no".

Labels are whitespace-collapsed and HTML entities decoded, matching the
normalizer the suite applies to both sides.

## title
| page | label |
|---|---|
| 0001 | Top Nutrition Trends for Fall 2025: What Fitness Experts Are Eating (and How Scratch Makes It Easy) |
| 0002 | Top 10 Health and Nutrition Trends to Watch |
| 0003 | 5 Trends from Nutrition 2025 |
| 0004 | The 7 Biggest Diet and Nutrition Trends in 2025, According to Nutritionists |
| 0005 | What is Cloud Computing? |
| 0006 | Top 10: Best Language Learning App (tested by experts) |
| 0007 | 34 Top Photography Trends in 2025 |
| 0008 | Recent Trends in Photography |
| 0009 | How To Book a Flight For Beginners |
| 0010 | These are the best major appliances of 2025 |
| 0011 | How To Design A Room Like An Interior Designer [Step By Step] |
| 0012 | 10 Easy Steps for a Great Interior Design |
| 0013 | Top Fitness Equipment Trends for Campus Recreation in 2025 |
| 0014 | TIPS FOR ONLINE SUCCESS |
| 0015 | 10 Tips to Successfully Complete Online Courses |
| 0016 | How Machine Learning is Shaping eCommerce – 10 Benefits, Use Cases, Best Practices |
| 0017 | How Machine Learning Personalizes Ecommerce Shopping Experiences |
| 0018 | Need a Change? 7 Vital Tips on How to Rent a Car |
| 0019 | We’ve Compiled the Top 7 Blockchain SEO Agencies Specializing in Crypto and Web3 Projects |
| 0020 | Average Cost of Online College |
| 0021 | Online Tuition and Financing |
| 0022 | Top MBA Programs of 2025: Business School Rankings & Guides |
| 0023 | Wedding Planning Tools – Caterer Comparison Spreadsheet |
| 0024 | Comparing Different Types of Catering Services |
| 0025 | College Admissions Plans & Packages |
| 0026 | The Best Tax Prep Software of 2025 |
| 0027 | What Meditation Can Do for You (and How To Get Started) |
| 0028 | Free SEO Checker |
| 0029 | News ProductManagement Certification |
| 0030 | The best certificate programs and certifications in NYC |

## author
| page | label |
|---|---|
| 0001 | Andrew King |
| 0002 | Kelia Losa Reinoso |
| 0003 | Dylan Bailey, MS, RD, FAND |
| 0004 | Korin Miller |
| 0005 |  |
| 0006 | Christian Roth |
| 0007 | Taya Iv |
| 0008 | Flatworld Solutions Editorial Team |
| 0009 | Maria & Katerina |
| 0010 | Danielle DeSiato, Donna Enzmann, and Natalie Nguyen |
| 0011 | Tina Flint Huffman |
| 0012 |  |
| 0013 | Jessica Alexander |
| 0014 |  |
| 0015 |  |
| 0016 | Chirag Bhardwaj |
| 0017 | Pavlina Petkova |
| 0018 | Andrei Zakhareuski |
| 0019 | Stephen Jesudunsin |
| 0020 | Melanie Hanson |
| 0021 | Enrollment Team |
| 0022 |  |
| 0023 | Susan |
| 0024 | LEONARDO GARCIA |
| 0025 |  |
| 0026 | Genevieve Carlton, Ph.D. |
| 0027 | Cleveland Clinic |
| 0028 |  |
| 0029 |  |
| 0030 | Camila Karalyte |

## date
| page | label |
|---|---|
| 0001 | 2025-09-04 |
| 0002 | 2025-08-25 |
| 0003 | 2025-06-04 |
| 0004 | 2025-01-29 |
| 0005 |  |
| 0006 | 2025-07-20 |
| 0007 | 2025-08-19 |
| 0008 |  |
| 0009 | 2023-03-26 |
| 0010 | 2025-08-14 |
| 0011 | 2020-04-12 |
| 0012 |  |
| 0013 | 2025-02-10 |
| 0014 |  |
| 0015 | 2020-06-29 |
| 0016 | 2024-09-06 |
| 0017 | 2025-04-10 |
| 0018 | 2012-09-12 |
| 0019 | 2025-12-12 |
| 0020 | 2025-02-22 |
| 0021 | 2018-05-18 |
| 0022 |  |
| 0023 | 2024-12-09 |
| 0024 | 2022-09-26 |
| 0025 |  |
| 0026 | 2025-07-09 |
| 0027 | 2025-11-28 |
| 0028 |  |
| 0029 |  |
| 0030 | 2025-02-11 |

## description
| page | label |
|---|---|
| 0001 | Fall isn’t just pumpkin spice season—it’s also a time when nutrition and wellness trends take center stage. From athletes to busy professionals, everyone’s looking for ways to stay fueled, boost performance, and support long-term health. But staying on top of the latest advice while juggling school, work, and workouts? That’s easier said than done. At […] |
| 0002 | Discover the top nutrition trends for 2026, backed by real-time consumer data from Tastewise. See what’s driving demand across food, beverage, and wellness. |
| 0003 | The Nutrition 2025 meeting hosted annually by the American Society for Nutrition (ASN) brought together leading experts, thought leaders, and clinicians to Orlando to showcase the latest in nutrition science and practice. I’ve compiled 5 trends that stood out to me while walking the expo hall and si |
| 0004 | Nutritionists break down the biggest diet trends to expect in 2025, including plenty of protein, beans, and clean eating. |
| 0005 | Confused about cloud computing? Public cloud computing offers scalable and on-demand services. Learn about the types of cloud computing. |
| 0006 | Looking for the best language learning app? Our experts tested dozens of language study apps & here are our top 10 recommendations after months of learning. |
| 0007 | These are the top photography trends in 2025 that will help you find clients and take unforgettable photographs. |
| 0008 | Learn about recent trends in photography & how these trends effects photographers, studios, & corporations. Read the Flatworld Solutions article to know more. |
| 0009 | This guide on how to book a flight for beginners is your go-to tool to a stress-free flight-booking experience. |
| 0010 | Our experts award the best subject matter, from brands like Bosch, Samsung, and GE. |
| 0011 | This is my design process written down for decorating a space. The whole point though is to make it adaptable so it serves YOU, your home, and your loved ones. If you follow these guidelines, you will create a room that is comfortable, cohesive, functional for you and yours, and reflects your own personal style. It also doesn’t need to cost a fortune. |
| 0012 | Looking for a change? We’ve gathered the top design advice to help you make your home renovation dreams a reality! |
| 0013 | Campus recreation facilities have become integral to student life, offering a space for fitness, wellness, and community building. |
| 0014 |  |
| 0015 |  |
| 0016 | Explore how machine learning in eCommerce is driving change with 10 benefits, real-life use cases, & best practices for leveraging this technology effectively. |
| 0017 | See how machine learning personalizes shopping experiences by delivering real-time recommendations. Learn how AI tailors the journey for every customer. |
| 0018 | Renting a vehicle might be a little costly, but it opens up possibilities. This is what you do if you need to haul something or get a weekend car just for fun. |
| 0019 | Discover the top blockchain SEO agencies helping crypto, DeFi, and Web3 projects rank higher and drive organic traffic in the decentralized world of 2025. |
| 0020 | We examined the typical costs a student studying online incurs to earn a degree and compared them to in-person tuition rates. |
| 0021 | Learn What You Need to Know about Tuition and Fees for Online Students at Liberty University Online and Plan Your Education Effectively. |
| 0022 | A ranking where no business schools are excluded and HBS is #1. Get the info you need about the best business schools in the US. |
| 0023 | To help you compare the caterers you love, we have put together a Caterer Comparison Spreadsheet to help make choosing the right one easier. |
| 0024 | When you're planning an event, one of the first things you need to do is decide on the catering. There are many different types of catering services available, and it can be difficult to know which one is right for your event. In this blog post, we'll compare three different types of catering services—full service, pick-up/drop-off, and in-house—to help you make an informed decision. Full Service Catering If you're looking for a complete A-to-Z catering experience, then full service catering is |
| 0025 | Professional Tutoring offers custom college admissions plans for grades 6–12, guiding students through academics, essays, interviews, and Ivy League-level preparation. |
| 0026 | What are the best tax software programs for accountants, small business owners, and individuals in 2025? Our guide introduces the top options. |
| 0027 | From breath meditation to yoga nidra, all types of meditation aim to help you feel more relaxed and present. It can improve stress, mood, memory and more. |
| 0028 | Instantly review your website for free with the SEO checker from Seobility and get tips for a better search engine optimization and higher rankings. |
| 0029 | Our exclusive program is designed specifically for news professionals to gain the product strategy, technical expertise, and change management skills necessary to lead news product development and innovation. |
| 0030 | From Microsoft to Adobe and AutoCAD, these are the classes you need to get your career certifiably on track. |

## language
| page | label |
|---|---|
| 0001 | en-US |
| 0002 | en-GB |
| 0003 | en |
| 0004 | en-US |
| 0005 | en-US |
| 0006 | en-US |
| 0007 | en-US |
| 0008 | en |
| 0009 | en-US |
| 0010 | en |
| 0011 | en-US |
| 0012 | en |
| 0013 | en-US |
| 0014 | en |
| 0015 | en-US |
| 0016 | en |
| 0017 | en-US |
| 0018 | en |
| 0019 | en |
| 0020 | en-US |
| 0021 | en-US |
| 0022 | en-US |
| 0023 | en-US |
| 0024 | en |
| 0025 | en-US |
| 0026 | en-US |
| 0027 | en |
| 0028 | en-US |
| 0029 | en-US |
| 0030 | en-US |

## json_ld
| page | label |
|---|---|
| 0001 | yes |
| 0002 | yes |
| 0003 | yes |
| 0004 | yes |
| 0005 | no |
| 0006 | yes |
| 0007 | yes |
| 0008 | yes |
| 0009 | yes |
| 0010 | yes |
| 0011 | yes |
| 0012 | no |
| 0013 | yes |
| 0014 | no |
| 0015 | no |
| 0016 | yes |
| 0017 | yes |
| 0018 | yes |
| 0019 | yes |
| 0020 | yes |
| 0021 | yes |
| 0022 | yes |
| 0023 | yes |
| 0024 | yes |
| 0025 | yes |
| 0026 | yes |
| 0027 | yes |
| 0028 | yes |
| 0029 | yes |
| 0030 | yes |

## opengraph
| page | label |
|---|---|
| 0001 | yes |
| 0002 | yes |
| 0003 | yes |
| 0004 | yes |
| 0005 | yes |
| 0006 | yes |
| 0007 | yes |
| 0008 | yes |
| 0009 | yes |
| 0010 | yes |
| 0011 | yes |
| 0012 | yes |
| 0013 | yes |
| 0014 | yes |
| 0015 | no |
| 0016 | yes |
| 0017 | yes |
| 0018 | yes |
| 0019 | yes |
| 0020 | yes |
| 0021 | yes |
| 0022 | yes |
| 0023 | yes |
| 0024 | yes |
| 0025 | yes |
| 0026 | yes |
| 0027 | yes |
| 0028 | yes |
| 0029 | yes |
| 0030 | yes |
