#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Verified DW8XL PS4 officer (U000..U081) and weapon (W000..W081) LINKDATA slot catalog.

Derived from UpdateData/PATCH/DATA/UnitModelRsc.bin, LINKDATA0..3.IDX, LINKDATA slot 1,
and 1.04 UpdateData/PATCH/DATA/ override filenames.
"""
import re

OFFICERS = (
    {'kind': 'officer', 'id': 0, 'code': 'U000', 'zh': '夏侯惇', 'zh_tw': '夏侯惇', 'en': 'Xiahou Dun', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 702, 'all_slots': ((702, 'LINKDATA1'), (703, 'LINKDATA'), (704, 'LINKDATA1'), (705, 'LINKDATA1'), (706, 'LINKDATA1'), (707, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 1, 'code': 'U001', 'zh': '典韦', 'zh_tw': '典韋', 'en': 'Dian Wei', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 708, 'all_slots': ((708, 'LINKDATA1'), (709, 'LINKDATA1'), (710, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 2, 'code': 'U002', 'zh': '司马懿', 'zh_tw': '司馬懿', 'en': 'Sima Yi', 'faction': 'Jin', 'pack': 'LINKDATA', 'slot': 711, 'all_slots': ((711, 'LINKDATA'), (712, 'LINKDATA1'), (713, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 3, 'code': 'U003', 'zh': '张辽', 'zh_tw': '張遼', 'en': 'Zhang Liao', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 714, 'all_slots': ((714, 'LINKDATA1'), (715, 'LINKDATA1'), (716, 'LINKDATA1'), (717, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ('U003_Chouryou_04.bin.gz', 'U003_Chouryou_05.bin.gz')},
    {'kind': 'officer', 'id': 4, 'code': 'U004', 'zh': '曹操', 'zh_tw': '曹操', 'en': 'Cao Cao', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 718, 'all_slots': ((718, 'LINKDATA1'), (719, 'LINKDATA1'), (720, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 5, 'code': 'U005', 'zh': '周瑜', 'zh_tw': '周瑜', 'en': 'Zhou Yu', 'faction': 'Wu', 'pack': 'LINKDATA1', 'slot': 721, 'all_slots': ((721, 'LINKDATA1'), (722, 'LINKDATA1'), (723, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 6, 'code': 'U006', 'zh': '陆逊', 'zh_tw': '陸遜', 'en': 'Lu Xun', 'faction': 'Wu', 'pack': 'LINKDATA2', 'slot': 724, 'all_slots': ((724, 'LINKDATA2'), (725, 'LINKDATA2'), (726, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 7, 'code': 'U007', 'zh': '孙尚香', 'zh_tw': '孫尚香', 'en': 'Sun Shangxiang', 'faction': 'Wu', 'pack': 'LINKDATA', 'slot': 727, 'all_slots': ((727, 'LINKDATA'), (728, 'LINKDATA1'), (729, 'LINKDATA1'), (730, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 8, 'code': 'U008', 'zh': '甘宁', 'zh_tw': '甘寧', 'en': 'Gan Ning', 'faction': 'Wu', 'pack': 'LINKDATA2', 'slot': 731, 'all_slots': ((731, 'LINKDATA2'), (732, 'LINKDATA2'), (733, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 9, 'code': 'U009', 'zh': '孙坚', 'zh_tw': '孫堅', 'en': 'Sun Jian', 'faction': 'Wu', 'pack': 'LINKDATA1', 'slot': 734, 'all_slots': ((734, 'LINKDATA1'), (735, 'LINKDATA1'), (736, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 10, 'code': 'U010', 'zh': '赵云', 'zh_tw': '趙雲', 'en': 'Zhao Yun', 'faction': 'Shu', 'pack': 'LINKDATA1', 'slot': 737, 'all_slots': ((737, 'LINKDATA1'), (738, 'LINKDATA1'), (739, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 11, 'code': 'U011', 'zh': '关羽', 'zh_tw': '關羽', 'en': 'Guan Yu', 'faction': 'Shu', 'pack': 'LINKDATA', 'slot': 740, 'all_slots': ((740, 'LINKDATA'), (741, 'LINKDATA1'), (742, 'LINKDATA1'), (743, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 12, 'code': 'U012', 'zh': '张飞', 'zh_tw': '張飛', 'en': 'Zhang Fei', 'faction': 'Shu', 'pack': 'LINKDATA1', 'slot': 744, 'all_slots': ((744, 'LINKDATA1'), (745, 'LINKDATA1'), (746, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 13, 'code': 'U013', 'zh': '诸葛亮', 'zh_tw': '諸葛亮', 'en': 'Zhuge Liang', 'faction': 'Shu', 'pack': 'LINKDATA1', 'slot': 747, 'all_slots': ((747, 'LINKDATA1'), (748, 'LINKDATA1'), (749, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 14, 'code': 'U014', 'zh': '刘备', 'zh_tw': '劉備', 'en': 'Liu Bei', 'faction': 'Shu', 'pack': 'LINKDATA', 'slot': 750, 'all_slots': ((750, 'LINKDATA'), (751, 'LINKDATA1'), (752, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 15, 'code': 'U015', 'zh': '貂蝉', 'zh_tw': '貂蟬', 'en': 'Diaochan', 'faction': 'Other', 'pack': 'LINKDATA1', 'slot': 753, 'all_slots': ((753, 'LINKDATA1'), (754, 'LINKDATA1'), (755, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 16, 'code': 'U016', 'zh': '吕布', 'zh_tw': '呂布', 'en': 'Lu Bu', 'faction': 'Other', 'pack': 'LINKDATA1', 'slot': 756, 'all_slots': ((756, 'LINKDATA1'), (757, 'LINKDATA1'), (758, 'LINKDATA1')), 'patch_104': 'U016_Ryofu_00.bin.gz', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 17, 'code': 'U017', 'zh': '许褚', 'zh_tw': '許褚', 'en': 'Xu Zhu', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 759, 'all_slots': ((759, 'LINKDATA1'), (760, 'LINKDATA1'), (761, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 18, 'code': 'U018', 'zh': '夏侯渊', 'zh_tw': '夏侯淵', 'en': 'Xiahou Yuan', 'faction': 'Wei', 'pack': 'LINKDATA', 'slot': 762, 'all_slots': ((762, 'LINKDATA'), (763, 'LINKDATA1'), (764, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 19, 'code': 'U019', 'zh': '徐晃', 'zh_tw': '徐晃', 'en': 'Xu Huang', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 765, 'all_slots': ((765, 'LINKDATA1'), (766, 'LINKDATA1'), (767, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 20, 'code': 'U020', 'zh': '张郃', 'zh_tw': '張郃', 'en': 'Zhang He', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 768, 'all_slots': ((768, 'LINKDATA1'), (769, 'LINKDATA1'), (770, 'LINKDATA1'), (771, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 21, 'code': 'U021', 'zh': '曹仁', 'zh_tw': '曹仁', 'en': 'Cao Ren', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 772, 'all_slots': ((772, 'LINKDATA1'), (773, 'LINKDATA1'), (774, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 22, 'code': 'U022', 'zh': '曹丕', 'zh_tw': '曹丕', 'en': 'Cao Pi', 'faction': 'Wei', 'pack': 'LINKDATA2', 'slot': 775, 'all_slots': ((775, 'LINKDATA2'), (776, 'LINKDATA2'), (777, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 23, 'code': 'U023', 'zh': '太史慈', 'zh_tw': '太史慈', 'en': 'Taishi Ci', 'faction': 'Wu', 'pack': 'LINKDATA1', 'slot': 778, 'all_slots': ((778, 'LINKDATA1'), (779, 'LINKDATA1'), (780, 'LINKDATA1'), (781, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 24, 'code': 'U024', 'zh': '吕蒙', 'zh_tw': '呂蒙', 'en': 'Lu Meng', 'faction': 'Wu', 'pack': 'LINKDATA2', 'slot': 782, 'all_slots': ((782, 'LINKDATA2'), (783, 'LINKDATA2'), (784, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 25, 'code': 'U025', 'zh': '黄盖', 'zh_tw': '黃蓋', 'en': 'Huang Gai', 'faction': 'Wu', 'pack': 'LINKDATA1', 'slot': 785, 'all_slots': ((785, 'LINKDATA1'), (786, 'LINKDATA1'), (787, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 26, 'code': 'U026', 'zh': '周泰', 'zh_tw': '周泰', 'en': 'Zhou Tai', 'faction': 'Wu', 'pack': 'LINKDATA1', 'slot': 788, 'all_slots': ((788, 'LINKDATA1'), (789, 'LINKDATA1'), (790, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 27, 'code': 'U027', 'zh': '凌统', 'zh_tw': '凌統', 'en': 'Ling Tong', 'faction': 'Wu', 'pack': 'LINKDATA2', 'slot': 791, 'all_slots': ((791, 'LINKDATA2'), (792, 'LINKDATA2'), (793, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 28, 'code': 'U028', 'zh': '孙策', 'zh_tw': '孫策', 'en': 'Sun Ce', 'faction': 'Wu', 'pack': 'LINKDATA1', 'slot': 794, 'all_slots': ((794, 'LINKDATA1'), (795, 'LINKDATA1'), (796, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 29, 'code': 'U029', 'zh': '孙权', 'zh_tw': '孫權', 'en': 'Sun Quan', 'faction': 'Wu', 'pack': 'LINKDATA', 'slot': 797, 'all_slots': ((797, 'LINKDATA'), (798, 'LINKDATA1'), (799, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 30, 'code': 'U030', 'zh': '马超', 'zh_tw': '馬超', 'en': 'Ma Chao', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 800, 'all_slots': ((800, 'LINKDATA2'), (801, 'LINKDATA2'), (802, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 31, 'code': 'U031', 'zh': '黄忠', 'zh_tw': '黃忠', 'en': 'Huang Zhong', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 803, 'all_slots': ((803, 'LINKDATA2'), (804, 'LINKDATA2'), (805, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 32, 'code': 'U032', 'zh': '魏延', 'zh_tw': '魏延', 'en': 'Wei Yan', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 806, 'all_slots': ((806, 'LINKDATA2'), (807, 'LINKDATA2'), (808, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 33, 'code': 'U033', 'zh': '关平', 'zh_tw': '關平', 'en': 'Guan Ping', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 809, 'all_slots': ((809, 'LINKDATA2'), (810, 'LINKDATA2'), (811, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 34, 'code': 'U034', 'zh': '庞统', 'zh_tw': '龐統', 'en': 'Pang Tong', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 812, 'all_slots': ((812, 'LINKDATA2'), (813, 'LINKDATA2'), (814, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 35, 'code': 'U035', 'zh': '董卓', 'zh_tw': '董卓', 'en': 'Dong Zhuo', 'faction': 'Other', 'pack': 'LINKDATA1', 'slot': 815, 'all_slots': ((815, 'LINKDATA1'), (816, 'LINKDATA1'), (817, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 36, 'code': 'U036', 'zh': '袁绍', 'zh_tw': '袁紹', 'en': 'Yuan Shao', 'faction': 'Other', 'pack': 'LINKDATA1', 'slot': 818, 'all_slots': ((818, 'LINKDATA1'), (819, 'LINKDATA1'), (820, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 37, 'code': 'U037', 'zh': '张角', 'zh_tw': '張角', 'en': 'Zhang Jiao', 'faction': 'Other', 'pack': 'LINKDATA2', 'slot': 821, 'all_slots': ((821, 'LINKDATA2'), (822, 'LINKDATA2'), (823, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 38, 'code': 'U038', 'zh': '甄宓', 'zh_tw': '甄宓', 'en': 'Zhenji', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 824, 'all_slots': ((824, 'LINKDATA1'), (825, 'LINKDATA1'), (826, 'LINKDATA1'), (827, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 39, 'code': 'U039', 'zh': '小乔', 'zh_tw': '小喬', 'en': 'Xiaoqiao', 'faction': 'Wu', 'pack': 'LINKDATA2', 'slot': 828, 'all_slots': ((828, 'LINKDATA2'), (829, 'LINKDATA2'), (830, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 40, 'code': 'U040', 'zh': '月英', 'zh_tw': '月英', 'en': 'Yueying', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 831, 'all_slots': ((831, 'LINKDATA2'), (832, 'LINKDATA2'), (833, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 41, 'code': 'U041', 'zh': '孟获', 'zh_tw': '孟獲', 'en': 'Meng Huo', 'faction': 'Other', 'pack': 'LINKDATA2', 'slot': 834, 'all_slots': ((834, 'LINKDATA2'), (835, 'LINKDATA2'), (836, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 42, 'code': 'U042', 'zh': '蔡文姬', 'zh_tw': '蔡文姬', 'en': 'Cai Wenji', 'faction': 'Wei', 'pack': 'LINKDATA2', 'slot': 837, 'all_slots': ((837, 'LINKDATA2'), (838, 'LINKDATA2'), (839, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 43, 'code': 'U043', 'zh': '大乔', 'zh_tw': '大喬', 'en': 'Daqiao', 'faction': 'Wu', 'pack': 'LINKDATA2', 'slot': 840, 'all_slots': ((840, 'LINKDATA2'), (841, 'LINKDATA2'), (842, 'LINKDATA2')), 'patch_104': 'U043_Daikyou_00.bin.gz', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 44, 'code': 'U044', 'zh': '姜维', 'zh_tw': '姜維', 'en': 'Jiang Wei', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 843, 'all_slots': ((843, 'LINKDATA2'), (844, 'LINKDATA2'), (845, 'LINKDATA2'), (846, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 45, 'code': 'U045', 'zh': '贾诩', 'zh_tw': '賈詡', 'en': 'Jia Xu', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 847, 'all_slots': ((847, 'LINKDATA1'), (848, 'LINKDATA1'), (849, 'LINKDATA1'), (850, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 46, 'code': 'U046', 'zh': '司马师', 'zh_tw': '司馬師', 'en': 'Sima Shi', 'faction': 'Jin', 'pack': 'LINKDATA2', 'slot': 852, 'all_slots': ((852, 'LINKDATA2'), (851, 'LINKDATA2'), (855, 'LINKDATA2'), (856, 'LINKDATA2'), (853, 'LINKDATA2'), (854, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 47, 'code': 'U047', 'zh': '司马昭', 'zh_tw': '司馬昭', 'en': 'Sima Zhao', 'faction': 'Jin', 'pack': 'LINKDATA', 'slot': 857, 'all_slots': ((857, 'LINKDATA'), (858, 'LINKDATA2'), (859, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 48, 'code': 'U048', 'zh': '邓艾', 'zh_tw': '鄧艾', 'en': 'Deng Ai', 'faction': 'Jin', 'pack': 'LINKDATA2', 'slot': 860, 'all_slots': ((860, 'LINKDATA2'), (861, 'LINKDATA2'), (862, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ('U048_Tougai_04.bin.gz', 'U048_Tougai_05.bin.gz')},
    {'kind': 'officer', 'id': 49, 'code': 'U049', 'zh': '王元姬', 'zh_tw': '王元姬', 'en': 'Wang Yuanji', 'faction': 'Jin', 'pack': 'LINKDATA2', 'slot': 863, 'all_slots': ((863, 'LINKDATA2'), (864, 'LINKDATA2'), (865, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ('U049_Ougenki_04.bin.gz', 'U049_Ougenki_05.bin.gz')},
    {'kind': 'officer', 'id': 50, 'code': 'U050', 'zh': '钟会', 'zh_tw': '鍾會', 'en': 'Zhong Hui', 'faction': 'Jin', 'pack': 'LINKDATA2', 'slot': 866, 'all_slots': ((866, 'LINKDATA2'), (867, 'LINKDATA2'), (868, 'LINKDATA2'), (869, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 51, 'code': 'U051', 'zh': '诸葛诞', 'zh_tw': '諸葛誕', 'en': 'Zhuge Dan', 'faction': 'Jin', 'pack': 'LINKDATA2', 'slot': 870, 'all_slots': ((870, 'LINKDATA2'), (871, 'LINKDATA2'), (872, 'LINKDATA2'), (873, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 52, 'code': 'U052', 'zh': '夏侯霸', 'zh_tw': '夏侯霸', 'en': 'Xiahou Ba', 'faction': 'Jin', 'pack': 'LINKDATA2', 'slot': 874, 'all_slots': ((874, 'LINKDATA2'), (875, 'LINKDATA2'), (876, 'LINKDATA2'), (877, 'LINKDATA2'), (878, 'LINKDATA2'), (879, 'LINKDATA2'), (880, 'LINKDATA2'), (881, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 53, 'code': 'U053', 'zh': '郭淮', 'zh_tw': '郭淮', 'en': 'Guo Huai', 'faction': 'Jin', 'pack': 'LINKDATA2', 'slot': 882, 'all_slots': ((882, 'LINKDATA2'), (883, 'LINKDATA2'), (884, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 54, 'code': 'U054', 'zh': '丁奉', 'zh_tw': '丁奉', 'en': 'Ding Feng', 'faction': 'Wu', 'pack': 'LINKDATA2', 'slot': 885, 'all_slots': ((885, 'LINKDATA2'), (886, 'LINKDATA2'), (887, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 55, 'code': 'U055', 'zh': '刘禅', 'zh_tw': '劉禪', 'en': 'Liu Shan', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 888, 'all_slots': ((888, 'LINKDATA2'), (889, 'LINKDATA2'), (890, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 56, 'code': 'U056', 'zh': '星彩', 'zh_tw': '星彩', 'en': 'Xingcai', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 891, 'all_slots': ((891, 'LINKDATA2'), (892, 'LINKDATA2'), (893, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 57, 'code': 'U057', 'zh': '练师', 'zh_tw': '練師', 'en': 'Lianshi', 'faction': 'Wu', 'pack': 'LINKDATA1', 'slot': 894, 'all_slots': ((894, 'LINKDATA1'), (895, 'LINKDATA1'), (896, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 58, 'code': 'U058', 'zh': '马岱', 'zh_tw': '馬岱', 'en': 'Ma Dai', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 897, 'all_slots': ((897, 'LINKDATA2'), (898, 'LINKDATA2'), (899, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 59, 'code': 'U059', 'zh': '祝融', 'zh_tw': '祝融', 'en': 'Zhurong', 'faction': 'Other', 'pack': 'LINKDATA2', 'slot': 900, 'all_slots': ((900, 'LINKDATA2'), (901, 'LINKDATA2'), (902, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 60, 'code': 'U060', 'zh': '关索', 'zh_tw': '關索', 'en': 'Guan Suo', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 903, 'all_slots': ((903, 'LINKDATA2'), (904, 'LINKDATA2'), (905, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 61, 'code': 'U061', 'zh': '鲍三娘', 'zh_tw': '鮑三娘', 'en': 'Bao Sanniang', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 906, 'all_slots': ((906, 'LINKDATA2'), (907, 'LINKDATA2'), (908, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 62, 'code': 'U062', 'zh': '庞德', 'zh_tw': '龐德', 'en': 'Pang De', 'faction': 'Wei', 'pack': 'LINKDATA2', 'slot': 909, 'all_slots': ((909, 'LINKDATA2'), (910, 'LINKDATA2'), (911, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 63, 'code': 'U063', 'zh': '王异', 'zh_tw': '王異', 'en': 'Wang Yi', 'faction': 'Wei', 'pack': 'LINKDATA2', 'slot': 912, 'all_slots': ((912, 'LINKDATA2'), (913, 'LINKDATA2'), (914, 'LINKDATA2')), 'patch_104': 'U063_Oui_00.bin.gz', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 64, 'code': 'U064', 'zh': '郭嘉', 'zh_tw': '郭嘉', 'en': 'Guo Jia', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 915, 'all_slots': ((915, 'LINKDATA1'), (916, 'LINKDATA1'), (917, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 65, 'code': 'U065', 'zh': '徐庶', 'zh_tw': '徐庶', 'en': 'Xu Shu', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 918, 'all_slots': ((918, 'LINKDATA2'), (919, 'LINKDATA2'), (920, 'LINKDATA2'), (921, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 66, 'code': 'U066', 'zh': '左慈', 'zh_tw': '左慈', 'en': 'Zuo Ci', 'faction': 'Other', 'pack': 'LINKDATA2', 'slot': 922, 'all_slots': ((922, 'LINKDATA2'), (923, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 67, 'code': 'U067', 'zh': '乐进', 'zh_tw': '樂進', 'en': 'Yue Jin', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 924, 'all_slots': ((924, 'LINKDATA1'), (925, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 68, 'code': 'U068', 'zh': '李典', 'zh_tw': '李典', 'en': 'Li Dian', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 926, 'all_slots': ((926, 'LINKDATA1'), (927, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 69, 'code': 'U069', 'zh': '鲁肃', 'zh_tw': '魯肅', 'en': 'Lu Su', 'faction': 'Wu', 'pack': 'LINKDATA2', 'slot': 928, 'all_slots': ((928, 'LINKDATA2'), (929, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 70, 'code': 'U070', 'zh': '韩当', 'zh_tw': '韓當', 'en': 'Han Dang', 'faction': 'Wu', 'pack': 'LINKDATA1', 'slot': 930, 'all_slots': ((930, 'LINKDATA1'), (931, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 71, 'code': 'U071', 'zh': '关兴', 'zh_tw': '關興', 'en': 'Guan Xing', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 932, 'all_slots': ((932, 'LINKDATA2'), (933, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 72, 'code': 'U072', 'zh': '张苞', 'zh_tw': '張苞', 'en': 'Zhang Bao', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 934, 'all_slots': ((934, 'LINKDATA2'), (935, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 73, 'code': 'U073', 'zh': '关银屏', 'zh_tw': '關銀屏', 'en': 'Guan Yinping', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 936, 'all_slots': ((936, 'LINKDATA2'), (937, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 74, 'code': 'U074', 'zh': '贾充', 'zh_tw': '賈充', 'en': 'Jia Chong', 'faction': 'Jin', 'pack': 'LINKDATA2', 'slot': 938, 'all_slots': ((938, 'LINKDATA2'), (939, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 75, 'code': 'U075', 'zh': '文鸯', 'zh_tw': '文鴦', 'en': 'Wen Yang', 'faction': 'Jin', 'pack': 'LINKDATA2', 'slot': 940, 'all_slots': ((940, 'LINKDATA2'), (941, 'LINKDATA2'), (942, 'LINKDATA2'), (943, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 76, 'code': 'U076', 'zh': '张春华', 'zh_tw': '張春華', 'en': 'Zhang Chunhua', 'faction': 'Jin', 'pack': 'LINKDATA2', 'slot': 944, 'all_slots': ((944, 'LINKDATA2'), (945, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 77, 'code': 'U077', 'zh': '于禁', 'zh_tw': '于禁', 'en': 'Yu Jin', 'faction': 'Wei', 'pack': 'LINKDATA1', 'slot': 7594, 'all_slots': ((7594, 'LINKDATA1'), (7595, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 78, 'code': 'U078', 'zh': '朱然', 'zh_tw': '朱然', 'en': 'Zhu Ran', 'faction': 'Wu', 'pack': 'LINKDATA2', 'slot': 7596, 'all_slots': ((7596, 'LINKDATA2'), (7597, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 79, 'code': 'U079', 'zh': '法正', 'zh_tw': '法正', 'en': 'Fa Zheng', 'faction': 'Shu', 'pack': 'LINKDATA2', 'slot': 7598, 'all_slots': ((7598, 'LINKDATA2'), (7599, 'LINKDATA2')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 80, 'code': 'U080', 'zh': '陈宫', 'zh_tw': '陳宮', 'en': 'Chen Gong', 'faction': 'Other', 'pack': 'LINKDATA1', 'slot': 7600, 'all_slots': ((7600, 'LINKDATA1'), (7601, 'LINKDATA1')), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'officer', 'id': 81, 'code': 'U081', 'zh': '吕玲绮', 'zh_tw': '呂玲綺', 'en': 'Lu Lingqi', 'faction': 'Other', 'pack': 'LINKDATA1', 'slot': 7602, 'all_slots': ((7602, 'LINKDATA1'), (7603, 'LINKDATA1')), 'patch_104': 'U081_Ryoreiki_00.bin.gz', 'alt_patches_104': ()},
)

WEAPONS = (
    {'kind': 'weapon', 'id': 0, 'code': 'W000', 'zh': '朴刀', 'zh_tw': '朴刀', 'en': 'Podao', 'faction': '', 'pack': 'LINKDATA', 'slot': 7827, 'all_slots': ((7827, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 1, 'code': 'W001', 'zh': '手斧', 'zh_tw': '手斧', 'en': 'Hand Axe', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7828, 'all_slots': ((7828, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 2, 'code': 'W002', 'zh': '拂尘', 'zh_tw': '拂塵', 'en': 'Whisk', 'faction': '', 'pack': 'LINKDATA', 'slot': 7829, 'all_slots': ((7829, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 3, 'code': 'W003', 'zh': '双钺', 'zh_tw': '雙鉞', 'en': 'Twin Axes', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7830, 'all_slots': ((7830, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 4, 'code': 'W004', 'zh': '将剑', 'zh_tw': '將劍', 'en': 'General Sword', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7831, 'all_slots': ((7831, 'LINKDATA1'),), 'patch_104': 'W004_Shouken.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 5, 'code': 'W005', 'zh': '棍', 'zh_tw': '棍', 'en': 'Staff', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7832, 'all_slots': ((7832, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 6, 'code': 'W006', 'zh': '飞燕剑', 'zh_tw': '飛燕劍', 'en': 'Swallow Swords', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7833, 'all_slots': ((7833, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 7, 'code': 'W007', 'zh': '圈', 'zh_tw': '圈', 'en': 'Wheels', 'faction': '', 'pack': 'LINKDATA', 'slot': 7834, 'all_slots': ((7834, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 8, 'code': 'W008', 'zh': '锁分铜', 'zh_tw': '鎖分銅', 'en': 'Chain and Sickle', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7835, 'all_slots': ((7835, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 9, 'code': 'W009', 'zh': '九环刀', 'zh_tw': '九環刀', 'en': 'Nine Rings Blade', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7836, 'all_slots': ((7836, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 10, 'code': 'W010', 'zh': '龙枪', 'zh_tw': '龍槍', 'en': 'Dragon Spear', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7837, 'all_slots': ((7837, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 11, 'code': 'W011', 'zh': '偃月刀', 'zh_tw': '偃月刀', 'en': 'Crescent Blade', 'faction': '', 'pack': 'LINKDATA', 'slot': 7838, 'all_slots': ((7838, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 12, 'code': 'W012', 'zh': '双矛', 'zh_tw': '雙矛', 'en': 'Twin Pikes', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7839, 'all_slots': ((7839, 'LINKDATA1'),), 'patch_104': 'W012_Soubou.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 13, 'code': 'W013', 'zh': '羽扇', 'zh_tw': '羽扇', 'en': 'War Fan', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7840, 'all_slots': ((7840, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 14, 'code': 'W014', 'zh': '双剑', 'zh_tw': '雙劍', 'en': 'Twin Swords', 'faction': '', 'pack': 'LINKDATA', 'slot': 7841, 'all_slots': ((7841, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 15, 'code': 'W015', 'zh': '多节鞭', 'zh_tw': '多節鞭', 'en': 'Chain Whip', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7842, 'all_slots': ((7842, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 16, 'code': 'W016', 'zh': '方天戟', 'zh_tw': '方天戟', 'en': 'Halberd', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7843, 'all_slots': ((7843, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 17, 'code': 'W017', 'zh': '碎棒', 'zh_tw': '碎棒', 'en': 'Club', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7844, 'all_slots': ((7844, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 18, 'code': 'W018', 'zh': '鞭箭弓', 'zh_tw': '鞭箭弓', 'en': 'Bow and Rod', 'faction': '', 'pack': 'LINKDATA', 'slot': 7845, 'all_slots': ((7845, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 19, 'code': 'W019', 'zh': '大斧', 'zh_tw': '大斧', 'en': 'Great Axe', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7846, 'all_slots': ((7846, 'LINKDATA1'),), 'patch_104': 'W019_Daifu.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 20, 'code': 'W020', 'zh': '钩爪', 'zh_tw': '鉤爪', 'en': 'Claws', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7847, 'all_slots': ((7847, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 21, 'code': 'W021', 'zh': '牙壁', 'zh_tw': '牙壁', 'en': 'Spiked Shield', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7848, 'all_slots': ((7848, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 22, 'code': 'W022', 'zh': '双刃剑', 'zh_tw': '雙刃劍', 'en': 'Double-Edged Trident', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7849, 'all_slots': ((7849, 'LINKDATA1'),), 'patch_104': 'W022_Soujinken.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 23, 'code': 'W023', 'zh': '双鞭', 'zh_tw': '雙鞭', 'en': 'Twin Rods', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7850, 'all_slots': ((7850, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 24, 'code': 'W024', 'zh': '戟', 'zh_tw': '戟', 'en': 'Pike', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7851, 'all_slots': ((7851, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 25, 'code': 'W025', 'zh': '铁舟', 'zh_tw': '鐵舟', 'en': 'Armored Boat', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7852, 'all_slots': ((7852, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 26, 'code': 'W026', 'zh': '弧刀', 'zh_tw': '弧刀', 'en': 'Curved Sword', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7853, 'all_slots': ((7853, 'LINKDATA1'),), 'patch_104': 'W026_Kotou.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 27, 'code': 'W027', 'zh': '三节棍', 'zh_tw': '三節棍', 'en': 'Three-Section Staff', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7854, 'all_slots': ((7854, 'LINKDATA1'),), 'patch_104': 'W027_Sansetsukon.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 28, 'code': 'W028', 'zh': '旋棍', 'zh_tw': '旋棍', 'en': 'Tonfa', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7855, 'all_slots': ((7855, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 29, 'code': 'W029', 'zh': '刀', 'zh_tw': '刀', 'en': 'Sword', 'faction': '', 'pack': 'LINKDATA', 'slot': 7856, 'all_slots': ((7856, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 30, 'code': 'W030', 'zh': '枪', 'zh_tw': '槍', 'en': 'Spear', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7857, 'all_slots': ((7857, 'LINKDATA1'),), 'patch_104': 'W030_Yari.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 31, 'code': 'W031', 'zh': '弓', 'zh_tw': '弓', 'en': 'Bow', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7858, 'all_slots': ((7858, 'LINKDATA1'),), 'patch_104': 'W031_Yumi.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 32, 'code': 'W032', 'zh': '长柄双刀', 'zh_tw': '長柄雙刀', 'en': 'Twin Blade', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7859, 'all_slots': ((7859, 'LINKDATA1'),), 'patch_104': 'W032_Nagaesoutou_05.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 33, 'code': 'W033', 'zh': '大剑', 'zh_tw': '大劍', 'en': 'Great Sword', 'faction': '', 'pack': 'LINKDATA', 'slot': 7860, 'all_slots': ((7860, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 34, 'code': 'W034', 'zh': '翳扇', 'zh_tw': '翳扇', 'en': 'Great Fan', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7861, 'all_slots': ((7861, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 35, 'code': 'W035', 'zh': '炸弹', 'zh_tw': '炸彈', 'en': 'Bombs', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7862, 'all_slots': ((7862, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 36, 'code': 'W036', 'zh': '伸细剑', 'zh_tw': '伸細劍', 'en': 'Extending Blade', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7863, 'all_slots': ((7863, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 37, 'code': 'W037', 'zh': '锡杖', 'zh_tw': '錫杖', 'en': 'Shaman Rod', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7864, 'all_slots': ((7864, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 38, 'code': 'W038', 'zh': '笛', 'zh_tw': '笛', 'en': 'Flute', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7865, 'all_slots': ((7865, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 39, 'code': 'W039', 'zh': '铁扇', 'zh_tw': '鐵扇', 'en': 'Iron Fan', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7866, 'all_slots': ((7866, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 40, 'code': 'W040', 'zh': '战戈', 'zh_tw': '戰戈', 'en': 'Dagger-Axe', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7867, 'all_slots': ((7867, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 41, 'code': 'W041', 'zh': '鬼神手甲', 'zh_tw': '鬼神手甲', 'en': 'Gloves', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7868, 'all_slots': ((7868, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 42, 'code': 'W042', 'zh': '箜篌', 'zh_tw': '箜篌', 'en': 'Harp', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7869, 'all_slots': ((7869, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 43, 'code': 'W043', 'zh': '双杖', 'zh_tw': '雙杖', 'en': 'Pugil Sticks', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7870, 'all_slots': ((7870, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 44, 'code': 'W044', 'zh': '两刃枪', 'zh_tw': '兩刃槍', 'en': 'Double Voulge', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7871, 'all_slots': ((7871, 'LINKDATA1'),), 'patch_104': 'W044_Ryoujinsou.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 45, 'code': 'W045', 'zh': '锁镰', 'zh_tw': '鎖鐮', 'en': 'Chain Sickle', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7872, 'all_slots': ((7872, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 46, 'code': 'W046', 'zh': '迅雷剑', 'zh_tw': '迅雷劍', 'en': 'Lightning Sword', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7873, 'all_slots': ((7873, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 47, 'code': 'W047', 'zh': '烈击刀', 'zh_tw': '烈擊刀', 'en': 'Strike Blade', 'faction': '', 'pack': 'LINKDATA', 'slot': 7874, 'all_slots': ((7874, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 48, 'code': 'W048', 'zh': '螺旋枪', 'zh_tw': '螺旋槍', 'en': 'Drill Lance', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7875, 'all_slots': ((7875, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 49, 'code': 'W049', 'zh': '镖', 'zh_tw': '鏢', 'en': 'Throwing Knives', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7876, 'all_slots': ((7876, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 50, 'code': 'W050', 'zh': '飞翔剑', 'zh_tw': '飛翔劍', 'en': 'Flying Swords', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7877, 'all_slots': ((7877, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 51, 'code': 'W051', 'zh': '短铁鞭', 'zh_tw': '短鐵鞭', 'en': 'Short Pike', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7878, 'all_slots': ((7878, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 52, 'code': 'W052', 'zh': '破城枪', 'zh_tw': '破城槍', 'en': 'Siege Spear', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7879, 'all_slots': ((7879, 'LINKDATA1'),), 'patch_104': 'W052_Hajousou.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 53, 'code': 'W053', 'zh': '连弩炮', 'zh_tw': '連弩砲', 'en': 'Arm Cannon', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7880, 'all_slots': ((7880, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 54, 'code': 'W054', 'zh': '断月刃', 'zh_tw': '斷月刃', 'en': 'Crescent Edge', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7881, 'all_slots': ((7881, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 55, 'code': 'W055', 'zh': '细剑', 'zh_tw': '細劍', 'en': 'Rapier', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7882, 'all_slots': ((7882, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 56, 'code': 'W056', 'zh': '盾牌剑', 'zh_tw': '盾牌劍', 'en': 'Sword and Shield', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7883, 'all_slots': ((7883, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 57, 'code': 'W057', 'zh': '弩', 'zh_tw': '弩', 'en': 'Crossbow', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7884, 'all_slots': ((7884, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 58, 'code': 'W058', 'zh': '妖笔', 'zh_tw': '妖筆', 'en': 'Brush', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7885, 'all_slots': ((7885, 'LINKDATA1'),), 'patch_104': 'W058_Youhitsu.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 59, 'code': 'W059', 'zh': '飞刀', 'zh_tw': '飛刀', 'en': 'Chakram', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7886, 'all_slots': ((7886, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 60, 'code': 'W060', 'zh': '双节棍', 'zh_tw': '雙節棍', 'en': 'Nunchaku', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7887, 'all_slots': ((7887, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 61, 'code': 'W061', 'zh': '旋刃盘', 'zh_tw': '旋刃盤', 'en': 'Spinner', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7888, 'all_slots': ((7888, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 62, 'code': 'W062', 'zh': '狼牙棒', 'zh_tw': '狼牙棒', 'en': 'Mace', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7889, 'all_slots': ((7889, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 63, 'code': 'W063', 'zh': '笔架叉', 'zh_tw': '筆架叉', 'en': 'Trishula', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7890, 'all_slots': ((7890, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 64, 'code': 'W064', 'zh': '打球棍', 'zh_tw': '打球棍', 'en': 'Mace Rod', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7891, 'all_slots': ((7891, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 65, 'code': 'W065', 'zh': '击剑', 'zh_tw': '擊劍', 'en': 'Fencing Sword', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7892, 'all_slots': ((7892, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 66, 'code': 'W066', 'zh': '咒符', 'zh_tw': '咒符', 'en': 'Talismans', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7893, 'all_slots': ((7893, 'LINKDATA1'),), 'patch_104': 'W066_Jufu.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 67, 'code': 'W067', 'zh': '双钩', 'zh_tw': '雙鉤', 'en': 'Double Hooks', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7894, 'all_slots': ((7894, 'LINKDATA1'),), 'patch_104': 'W067_Soukou.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 68, 'code': 'W068', 'zh': '车旋戟', 'zh_tw': '車旋戟', 'en': 'Spinning Spear', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7895, 'all_slots': ((7895, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 69, 'code': 'W069', 'zh': '九齿钯', 'zh_tw': '九齒鈀', 'en': 'Rake', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7896, 'all_slots': ((7896, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 70, 'code': 'W070', 'zh': '短戟', 'zh_tw': '短戟', 'en': 'Short Halberd', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7897, 'all_slots': ((7897, 'LINKDATA1'),), 'patch_104': 'W070_Tangeki.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 71, 'code': 'W071', 'zh': '双翼刀', 'zh_tw': '雙翼刀', 'en': 'Twin Wings', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7898, 'all_slots': ((7898, 'LINKDATA1'),), 'patch_104': 'W071_Souyokutou.bin.gz', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 72, 'code': 'W072', 'zh': '连刃刺', 'zh_tw': '連刃刺', 'en': 'Bladebow', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7899, 'all_slots': ((7899, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 73, 'code': 'W073', 'zh': '双头锤', 'zh_tw': '雙頭錘', 'en': 'Dual-Headed Mace', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7900, 'all_slots': ((7900, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 74, 'code': 'W074', 'zh': '舞投刃', 'zh_tw': '舞投刃', 'en': 'Throwing Blades', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7901, 'all_slots': ((7901, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 75, 'code': 'W075', 'zh': '掷枪', 'zh_tw': '擲槍', 'en': 'Throwing Spears', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7902, 'all_slots': ((7902, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 76, 'code': 'W076', 'zh': '螳螂铁丝', 'zh_tw': '螳螂鐵絲', 'en': 'Mantis Wires', 'faction': '', 'pack': 'LINKDATA1', 'slot': 7903, 'all_slots': ((7903, 'LINKDATA1'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 77, 'code': 'W077', 'zh': '三尖刀', 'zh_tw': '三尖刀', 'en': 'Three-Point Blade', 'faction': '', 'pack': 'LINKDATA', 'slot': 7904, 'all_slots': ((7904, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 78, 'code': 'W078', 'zh': '火焰弓', 'zh_tw': '火焰弓', 'en': 'Flame Bow', 'faction': '', 'pack': 'LINKDATA', 'slot': 7905, 'all_slots': ((7905, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 79, 'code': 'W079', 'zh': '连结布', 'zh_tw': '連結布', 'en': 'Woven Cloth', 'faction': '', 'pack': 'LINKDATA', 'slot': 7906, 'all_slots': ((7906, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 80, 'code': 'W080', 'zh': '兵法简', 'zh_tw': '兵法簡', 'en': 'Art of War Scroll', 'faction': '', 'pack': 'LINKDATA', 'slot': 7907, 'all_slots': ((7907, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
    {'kind': 'weapon', 'id': 81, 'code': 'W081', 'zh': '十字戟', 'zh_tw': '十字戟', 'en': 'Crossed Pike', 'faction': '', 'pack': 'LINKDATA', 'slot': 7908, 'all_slots': ((7908, 'LINKDATA'),), 'patch_104': '', 'alt_patches_104': ()},
)

ALL_ENTRIES = OFFICERS + WEAPONS


def search(query='', kind='all'):
    """Case-insensitive search across officer/weapon code, Chinese/English names, faction, pack, or slot."""
    q = (query or "").strip().casefold()
    if kind == "officer":
        pool = OFFICERS
    elif kind == "weapon":
        pool = WEAPONS
    else:
        pool = ALL_ENTRIES
    if not q:
        return list(pool)
    hits = []
    for entry in pool:
        slots_str = " ".join(str(s) for s, _p in entry["all_slots"])
        hay = " ".join((entry["code"], entry["zh"], entry["zh_tw"], entry["en"],
                        entry["faction"], entry["pack"], str(entry["slot"]), slots_str,
                        entry["patch_104"])).casefold()
        if q in hay:
            hits.append(entry)
    return hits


def lookup_by_slot(slot):
    """Returns all catalog entries referencing decimal `slot`."""
    slot = int(slot)
    return [e for e in ALL_ENTRIES if any(s == slot for s, _p in e["all_slots"])]


def target_filename(entry, slot=None):
    """Returns a clean `<slot>_<slug>.bin` filename for a catalog entry."""
    num = int(entry["slot"] if slot is None else slot)
    slug = re.sub(r"[^a-z0-9]+", "_", entry["en"].lower()).strip("_") or entry["code"].lower()
    return f"{num}_{slug}.bin"
